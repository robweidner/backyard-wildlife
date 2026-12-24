// Runs the whole slice in a browser: a simulated box, the paired home page, the
// sharing site and a pretend sharing service. Nothing may leave this computer.
// Run with `python3 -m tools.slice --check`. Requires @playwright/test.
// SLICE_SCREENSHOTS=folder saves phone and tablet pictures.
import { createServer } from "node:http";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const { chromium, expect } = createRequire(import.meta.url)("@playwright/test");
const repo = fileURLToPath(new URL("..", import.meta.url));
const shots = process.env.SLICE_SCREENSHOTS;
const PHONE = { width: 390, height: 844 };
const TABLET = { width: 1280, height: 800 };
const WAIT = { timeout: 20000 };

const slice = spawn(process.env.PYTHON ?? "python3", ["-m", "tools.slice", "--machine"], {
  cwd: repo,
  stdio: ["pipe", "pipe", "inherit"],
});
const said = [];
const listeners = new Set();
createInterface({ input: slice.stdout }).on("line", (line) => {
  said.push(JSON.parse(line));
  for (const look of listeners) look();
});
const ended = new Promise((resolve) => slice.on("exit", resolve));
/** Waits for the next message of a kind that has not been used yet. */
function hear(kind) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      listeners.delete(look);
      reject(new Error("The slice never said " + kind));
    }, 30000);
    const look = () => {
      const n = said.findIndex((message) => message.kind === kind);
      if (n < 0) return;
      clearTimeout(timer);
      listeners.delete(look);
      resolve(said.splice(n, 1)[0]);
    };
    listeners.add(look);
    look();
  });
}
const tell = (word) => slice.stdin.write(word + "\n");

let done = 0;
const step = (text) => console.log(`ok ${++done} - ${text}`);
const also = (text) => console.log(`ok   - ${text}`);

const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL,
  args: ["--mute-audio", "--disable-background-networking"],
});
const away = []; // requests to anything but this computer
const problems = [];

/** One device: its own cookies, and a record of what it asked, got and played. */
async function device(size) {
  const context = await browser.newContext({ viewport: size, reducedMotion: "reduce" });
  await context.route("**/*", (route) => {
    if (new URL(route.request().url()).hostname === "127.0.0.1") return route.continue();
    away.push(route.request().url());
    return route.abort();
  });
  await context.addInitScript(() => {
    globalThis.played = [];
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...args) {
      const samples = this.buffer.getChannelData(0);
      const one = { rate: this.buffer.sampleRate, length: samples.length, peak: 0, ended: false };
      for (const x of samples) one.peak = Math.max(one.peak, Math.abs(x));
      this.addEventListener("ended", () => (one.ended = true));
      globalThis.played.push(one);
      return start.apply(this, args);
    };
  });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  const got = { feed: null, feeds: 0, clips: new Map() };
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("response", async (response) => {
    const path = new URL(response.url()).pathname;
    if (response.request().method() === "OPTIONS" || response.status() !== 200) return;
    try {
      if (/\/feed$/.test(path)) {
        got.feed = await response.json();
        got.feeds++;
      } else if (/\/clips\//.test(path)) got.clips.set(path.match(/([0-9a-f]{32})(\.wav)?$/)[1], await response.body());
    } catch {
      // The page moved on before the reply was read.
    }
  });
  const button = (name, exact = true) => page.getByRole("button", { name, exact });
  const shot = async (name, fullPage = false) => {
    if (!shots) return;
    await page.evaluate(() => scrollTo(0, 0));
    await page.locator(".hero img:visible").evaluateAll((all) => Promise.all(all.map((img) => img.decode())));
    await page.screenshot({ path: join(shots, name + ".png"), fullPage });
  };
  /** Answers the card question if the page asks it. */
  const card = async (code) => {
    const box = page.getByRole("dialog").getByRole("textbox", { name: "Card code" });
    await box.fill(code);
    await page.keyboard.press("Enter");
  };
  const plays = async (id) => {
    await expect(button("Stop sound")).toBeVisible();
    await page.waitForFunction(() => played.at(-1)?.ended, null, { timeout: 10000 });
    const sound = await page.evaluate(() => played.at(-1));
    assert.deepEqual([sound.length, sound.rate], [96000, 32000]);
    assert(sound.peak > 0.1, "The clip was silent");
    const file = got.clips.get(id);
    assert.equal(file.length, 192044);
    return createHash("sha256").update(file).digest("hex");
  };
  return { context, page, got, button, shot, card, plays };
}

/** Repeats a look until it gives something. */
async function until(look, what, limit = 25000) {
  const stop = performance.now() + limit;
  while (performance.now() < stop) {
    const found = await look();
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error("Timed out: " + what);
}
const ids = (feed) => (feed?.sightings ?? []).map((s) => s.id);

try {
  // 1. A simulated box in a temporary home folder.
  const at = await hear("ready");
  assert.match(at.state, /yard-slice-[^/]+\/\.local\/state\/backyard-wildlife\/simulate$/);
  const secret = () => JSON.parse(readFileSync(join(at.state, "share.json"), "utf8"));
  step("A simulated box runs in a temporary home folder");

  // 2. The owner with the card, then a tablet with an eight-digit code.
  const phone = await device(PHONE);
  await phone.page.goto(at.home + "#" + at.card);
  await expect(phone.page.getByRole("heading", { level: 1 })).toHaveText("Set up your box");
  assert.equal(phone.page.url(), at.home);
  await phone.page.getByLabel("A name for this device").fill("Phone");
  await phone.button("Connect").click();
  await expect(phone.page.locator(".name").first()).toBeVisible(WAIT);
  await phone.button("Settings").click();
  await phone.button("Add a screen").click();
  await phone.card(at.card);
  const code = await phone.page.locator(".big").textContent();
  await phone.button("Done").click();
  const tablet = await device(TABLET);
  await tablet.page.goto(at.home);
  await expect(tablet.page.getByRole("heading", { level: 1 })).toHaveText("Connect this device");
  await tablet.page.getByLabel("Eight-digit code").fill(code);
  await tablet.page.getByLabel("A name for this device").fill("Tablet");
  await tablet.button("Connect").click();
  await expect(tablet.page.locator(".name").first()).toBeVisible(WAIT);
  await tablet.button("Settings").click();
  await expect(tablet.page.getByText("This device can watch and play sounds")).toBeVisible();
  await tablet.button("Back to the birds").click();
  step("An owner page pairs with the card code, then a tablet page with an eight-digit code");

  // 3. Link the box. The first try is by the wrong account, and is refused.
  const siteCode = async (screen, email) => {
    await screen.page.goto(at.site + "link");
    await screen.page.getByLabel("Email address").fill(email);
    await screen.button("Email me a code").click();
    const mail = await hear("mail");
    assert.equal(mail.email, email);
    await screen.page.getByLabel("Six-digit code").fill(mail.code);
    await screen.button("Sign in").click();
    await expect(screen.page.getByRole("heading", { level: 1 })).toHaveText("Link a box");
  };
  const askToShare = async () => {
    await phone.button("Turn on sharing").click();
    await phone.page.getByRole("dialog").getByRole("button", { name: "Turn on sharing" }).click();
    return phone.page.locator(".big").textContent();
  };
  const approve = async (screen, shown) => {
    await screen.page.getByRole("textbox", { name: "Code" }).fill(shown);
    await screen.button("Link this box").click();
    await expect(screen.page.getByRole("heading", { level: 1 })).toHaveText("One step left");
  };
  // Other checks here use the pages' own addresses, so ask the service directly.
  const sharing = () => phone.page.evaluate(async () => (await (await fetch("/v1/settings")).json()).sharing);
  const stranger = await device(PHONE);
  await siteCode(stranger, at.stranger);
  const linkCode = await askToShare();
  await phone.page.reload();
  await phone.button("Settings").click();
  await expect(phone.page.locator(".big")).toHaveText(linkCode);
  also("A reload of the settings page keeps the link code");
  await approve(stranger, linkCode);
  await expect(phone.page.locator("strong")).toHaveText("s…@example.com", WAIT);
  await phone.button("Refuse").click();
  await phone.card(at.card);
  await expect(phone.page.locator("#sharing")).toContainText("Nothing leaves your home");
  await stranger.page.goto(at.site);
  await expect(stranger.page.getByRole("heading", { level: 1 })).toBeVisible();
  await until(() => stranger.got.feed, "the stranger's feed");
  assert.deepEqual(stranger.got.feed.sightings, []);
  await stranger.context.close();
  also("A wrong account can be refused, and gets nothing");

  const cloud = await device(PHONE);
  await siteCode(cloud, at.owner);
  await approve(cloud, await askToShare());
  await expect(phone.page.locator("strong")).toHaveText("o…@example.com", WAIT);
  await expect(phone.page.getByText("Nothing is sent until you confirm")).toBeVisible();
  await phone.button("This is my account").click();
  await expect(phone.page.locator("#sharing")).toContainText("Shared with o…@example.com", WAIT);
  step("The box is linked after the owner sees and confirms the account");

  // 4. The same ids on both pages.
  const look = async () => {
    cloud.got.feed = null;
    await cloud.page.goto(at.site);
    await until(() => cloud.got.feed, "the cloud feed");
    return cloud.got.feed;
  };
  const shared = await until(async () => {
    const feed = await look();
    return ids(feed).length >= 2 && feed;
  }, "shared birds");
  await until(() => ids(tablet.got.feed).includes(ids(shared).at(-1)), "the same bird at home");
  const first = shared.sightings[0].at;
  const last = shared.sightings.at(-1).at;
  const home = tablet.got.feed.sightings.filter((s) => s.at >= first && s.at <= last);
  assert.deepEqual(home.map((s) => [s.id, s.at, s.species, s.name]), shared.sightings.map((s) => [s.id, s.at, s.species, s.name]));
  for (const [screen, feed] of [[cloud, shared], [tablet, tablet.got.feed]])
    await expect(screen.page.locator(".name").last()).toHaveText(feed.sightings[0].name);
  step(`The home page and the cloud page show the same ${home.length} sighting ids`);

  // 5. The clip, first on the cloud page, then at home.
  await phone.button("Turn on sound clips").click();
  await expect(phone.page.getByRole("dialog")).toContainText("not been tested on real ones");
  await phone.button("Share clips").click();
  await expect(phone.button("Turn off sound clips")).toBeVisible();
  const ready = (feed) => feed?.sightings.findLast((s) => s.clip === "ready");
  const one = await until(async () => ready(await look()), "a shared clip", 40000);
  assert.equal(await tablet.page.getByRole("button", { name: /Play/ }).count(), 0);
  const choose = async (screen, id) => {
    // The list is newest first, and the page keeps the same order as the feed.
    const n = ids(screen.got.feed).reverse().indexOf(id);
    await screen.page.locator(".birds li").nth(n).locator(".bird").click();
    await expect(screen.page.locator("button.main")).toHaveAttribute("data-id", id);
  };
  await choose(cloud, one.id);
  await cloud.button("Play sound").click();
  const cloudClip = await cloud.plays(one.id);
  await phone.button("Turn on sound at home").click();
  await phone.button("Turn on").click();
  await expect(phone.button("Turn off sound at home")).toBeVisible();
  await until(() => tablet.got.feed.sightings.find((s) => s.id === one.id)?.clip === "ready", "the clip at home");
  await expect(tablet.page.getByRole("button", { name: /^Play / }).first()).toBeVisible();
  // New birds move the list, so press the one that belongs to the shared clip.
  await until(async () => {
    try {
      await choose(tablet, one.id);
      return true;
    } catch {
      return false;
    }
  }, "the same bird on the tablet");
  await tablet.button("Play sound").click();
  assert.equal(await tablet.plays(one.id), cloudClip);
  step("The same clip plays on the cloud page, and at home once home clips are on");
  await phone.shot("home-settings-phone", true);
  await phone.page.locator("#sharing").scrollIntoViewIfNeeded();
  await tablet.shot("home-tablet");
  await look();
  await choose(cloud, one.id);
  await cloud.shot("cloud-phone");
  await cloud.page.setViewportSize(TABLET);
  await cloud.shot("cloud-tablet");
  await cloud.page.setViewportSize(PHONE);

  // 6. Without consent, the box sends no clip and the service takes none.
  await phone.button("Turn off sound clips").click();
  await expect(phone.button("Turn on sound clips")).toBeVisible();
  const off = tablet.got.feed.now;
  const later = await until(
    () => tablet.got.feed.sightings.find((s) => s.at > off + 1 && s.clip === "ready"),
    "a clip at home without consent",
  );
  await until(async () => ids(await look()).includes(later.id), "its name in the cloud");
  await new Promise((resolve) => setTimeout(resolve, 7000)); // longer than the shortened hold
  assert.equal((await look()).sightings.find((s) => s.id === later.id).clip, "none");
  const { station_id, station_key } = secret();
  const clip = tablet.got.clips.get(one.id);
  const put = async (id) => {
    const response = await fetch(`${at.service}/v1/box/clips/${id}`, {
      method: "PUT",
      headers: {
        Authorization: "Bearer " + station_key,
        "X-Station": station_id,
        "Content-Type": "audio/wav",
        "X-Content-SHA256": createHash("sha256").update(clip).digest("hex"),
      },
      body: clip,
    });
    return [response.status, (await response.json()).error?.code];
  };
  assert.deepEqual(await put(later.id), [403, "consent_needed"]);
  step("With consent off the box sends no clip, and the service refuses one");

  // 7. Delete the shared clip.
  await choose(cloud, one.id);
  await cloud.button("Delete sound").click();
  await cloud.button("Delete").click();
  await expect(cloud.button("Delete sound")).toBeHidden();
  await expect(cloud.button("Play sound")).toBeHidden();
  assert.equal((await look()).sightings.find((s) => s.id === one.id).clip, "removed");
  const gone = await cloud.page.evaluate(
    async ([service, station, id]) => {
      const token = JSON.parse(localStorage.getItem("yard-chorus-session")).access_token;
      const url = `${service}/storage/v1/object/authenticated/clips/${station}/${id}.wav`;
      return (await fetch(url, { headers: { Authorization: "Bearer " + token } })).status;
    },
    [at.service, station_id, one.id],
  );
  assert.equal(gone, 404);
  step("A deleted clip leaves the cloud page and cannot be fetched again");

  // A page from another address, opened by the owner's own browser.
  const evil = await phone.context.newPage();
  const other = createServer((_, reply) => reply.writeHead(200, { "Content-Type": "text/html" }).end("<p>Other page</p>"));
  await new Promise((ready) => other.listen(0, "127.0.0.1", ready));
  const refused = [];
  evil.on("response", (r) => r.request().method() === "POST" && refused.push(r.status()));
  await evil.goto(`http://127.0.0.1:${other.address().port}/`);
  const read = await evil.evaluate(async (address) => {
    const tries = {};
    for (const path of ["v1/feed", "v1/settings", "v1/status"])
      tries[path] = await fetch(address + path, { credentials: "include" }).then((r) => r.text(), () => "blocked");
    for (const path of ["v1/challenge", "v1/pair", "v1/owner"])
      await fetch(address + path, { method: "POST", mode: "no-cors", credentials: "include", body: "{}" }).catch(() => {});
    return tries;
  }, at.home);
  assert.deepEqual(read, { "v1/feed": "blocked", "v1/settings": "blocked", "v1/status": "blocked" });
  await until(() => refused.length === 3, "three refusals");
  assert.deepEqual(refused, [403, 403, 403]);
  await evil.close();
  other.closeAllConnections();
  other.close();
  also("A page from another address cannot read or change the box");

  // 8. Stop the cloud.
  tell("stop");
  await hear("stopped");
  const before = ids(tablet.got.feed);
  await until(() => {
    const now = ids(tablet.got.feed);
    return now.filter((id) => !before.includes(id)).length >= 2;
  }, "new birds at home without the cloud");
  await expect(tablet.page.locator(".state")).toHaveText("Listening");
  await until(async () => (await sharing()).state === "retrying", "the box noticing");
  await phone.button("Back to the birds").click();
  await phone.button("Settings").click();
  await expect(phone.page.locator("#sharing")).toContainText("the service is not answering");
  await phone.button("Back to the birds").click();
  await expect(phone.page.locator(".name").first()).toBeVisible();
  await phone.shot("home-phone");
  step("Home viewing carries on while the cloud is stopped");
  tell("start");
  await hear("started");
  await until(async () => (await sharing()).state === "on", "sharing again");

  // Stopping, and what the owner is told.
  await phone.button("Settings").click();
  await phone.button("Turn off sharing").click();
  if (await phone.page.getByRole("dialog").isVisible()) await phone.card(at.card);
  await expect(phone.page.locator("#sharing")).toContainText("Turning sharing on again needs a new code");
  await phone.shot("home-sharing-off-phone", true);
  tell("stop");
  await hear("stopped");
  await phone.button("Stop and delete everything shared").click();
  await phone.button("Delete").click();
  await expect(phone.page.locator("#sharing")).toContainText("has not confirmed it yet");
  tell("start");
  await hear("started");
  await until(async () => !(await sharing()).erasing, "the erase");
  await cloud.page.goto(at.site);
  await expect(cloud.page.getByRole("heading", { level: 1 })).toHaveText("No boxes yet");
  also("Sharing off says what it keeps, and a waiting erase finishes later");

  // 9. Nothing left this computer.
  tell("end");
  const end = await hear("end");
  assert.deepEqual(end.outside, []);
  assert.equal(end.errors, "");
  assert.equal(await ended, 0);
  assert.deepEqual(away, []);
  assert.deepEqual(problems, []);
  step("No request left this computer");
} finally {
  await browser.close();
  slice.stdin.end();
  if (slice.exitCode === null) {
    const timer = setTimeout(() => slice.kill("SIGINT"), 15000);
    await ended;
    clearTimeout(timer);
  }
}
assert.equal(done, 9);
console.log("The slice passed all nine steps");
