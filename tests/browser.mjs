// Optional local browser checks. Requires @playwright/test and its Chromium build.
// Run with `node tests/browser.mjs`. BROWSER_CHANNEL=chrome uses installed Chrome.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const { chromium, expect } = createRequire(import.meta.url)("@playwright/test");
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL,
  args: ["--mute-audio"],
});
try {
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
    reducedMotion: "reduce",
    timezoneId: "UTC",
    locale: "en-GB",
  });
  page.setDefaultTimeout(4000);
  const errors = [];
  const replays = [];
  page.on("pageerror", (err) => errors.push(err.message));
  const origin = "http://127.0.0.1:49999";
  const key = randomBytes(32).toString("base64url");
  const url = origin + "/#" + key;
  const token = randomBytes(16).toString("hex");
  const time = Date.UTC(2026, 5, 1, 12);
  await page.clock.install({ time: new Date(time - 60000) });
  await page.clock.pauseAt(new Date(time));
  const current = time / 1000;
  const wren = [current - 3, "Thryothorus ludovicianus", "Carolina Wren"];
  const jay = [current - 3, "Cyanocitta cristata", "Blue Jay"];
  const finch = [current - 60, "Haemorhous mexicanus", "House Finch"];
  let demo = false,
    weatherDown = false,
    weatherCalls = 0;
  let offline = false;
  let update, possible;
  let tests = 0;
  await page.route("**/*", async (route) => {
    const request = route.request();
    const { origin: host, pathname } = new URL(request.url());
    if (host !== origin) {
      errors.push("Unexpected request outside loopback");
      return route.abort();
    }
    if (
      pathname === "/" ||
      /^\/(guide\/[a-z-]+\.jpg|[a-z]+\.(css|js))$/.test(pathname)
    ) {
      const file = pathname === "/" ? "/index.html" : pathname;
      const path = fileURLToPath(new URL("../web" + file, import.meta.url));
      return route.fulfill({ path });
    }
    if (request.headers().authorization !== "Bearer " + key) {
      errors.push("Unauthorized station request");
      return route.abort();
    }
    switch (pathname) {
      case "/config":
        return route.fulfill({
          json: {
            name: "Garden",
            demo,
            weather: true,
            latitude: 0,
            longitude: 0,
            photos: [],
          },
        });
      case "/weather":
        weatherCalls++;
        return route.fulfill(
          weatherDown
            ? { status: 503 }
            : {
                json: {
                  at: current,
                  temperature: 20,
                  feels: 21,
                  humidity: 64,
                  wind: 16,
                  direction: 225,
                  code: 3,
                  day: true,
                },
              },
        );
      case "/matches":
        return route.fulfill(
          offline
            ? { status: 503 }
            : {
                json: {
                  at: current,
                  update,
                  possible,
                  events: [finch, jay, wren],
                  clips: demo ? [] : [[wren[0], wren[1], token]],
                  background: [jay.slice(0, 2)],
                },
              },
        );
      case "/wildlife":
        return route.fulfill({
          json: {
            online: true,
            last: current,
            events: [["dog", current - 100, current - 99, 1, true]],
          },
        });
      case "/bat-watch":
        return route.fulfill({
          json: {
            online: true,
            last: current,
            events: [[current - 120, 7, 32]],
          },
        });
      case "/speaker-test":
        assert.equal(request.method(), "POST");
        tests++;
        return route.fulfill({ status: 204 });
      case "/dog-sample":
      case "/replay":
        replays.push([
          pathname,
          request.method(),
          request.headers()["x-birds-clip"] ||
            request.headers()["x-dog-sample"],
        ]);
        return route.fulfill({ status: 410 });
      default:
        errors.push("Unexpected station request " + pathname);
        return route.abort();
    }
  });
  const find = (selector) => page.locator(selector);
  await page.goto(url);
  await expect(find("#phase")).toHaveText("Day");
  await expect(find("#time")).toHaveText("12:00");
  await expect(find("#degrees")).toHaveText("20°C");
  await expect(find("#sky")).toHaveText("Overcast");
  await find("#weatherNow").click();
  await expect(find("#wind")).toHaveText("SW 16 km/h");
  await expect(find("#humidity")).toHaveText("64%");
  await expect(find("#reported")).toContainText("12:00");
  await find("#units").click();
  await expect(find("#wind")).toHaveText("SW 10 mph");
  await expect(find("#feels")).toHaveText("70°F");
  await find("#closeWeather").click();
  await expect(find("#degrees")).toHaveText("68°F");
  assert.equal(weatherCalls, 1);
  assert.equal(new URL(page.url()).hash, "");
  await expect(find("#chorusCount")).toHaveText("3 species");
  await expect(find("#updateNotice")).toBeHidden();
  await expect(find("#bird")).toHaveText(wren[2]);
  await expect(find("#badge")).toHaveText("Bird matched");
  await expect(find("#flock .justMatched")).toHaveCount(2);
  possible = current;
  await find("#retry").click();
  await expect(find("#badge")).toHaveText("Possible bird");
  await expect(find("#chorusCount")).toHaveText("3 species");
  await find("#sound").click();
  await find("#speakerTest").click();
  await expect(find("#speakerTest")).toHaveText("Test speaker");
  assert.equal(tests, 1);
  assert.deepEqual(replays, []);
  await expect(find("#auto")).toHaveAttribute("aria-pressed", "false");
  await find("#done").click();
  await page.clock.fastForward(12000);
  await expect(find("#bird")).toHaveText(jay[2]);
  await expect(find("#badge")).toHaveText("Checking mic…");
  await expect(find("#count")).toContainText("Background match");
  await expect(find("#replay")).toBeHidden();
  await find("#info").click();
  await expect(find("#evidence")).toContainText(
    "Carolina Wren in the same three seconds",
  );
  await expect(find("#playMatch")).toBeHidden();
  await find("#closeGuide").click();
  await find("#recentBirds").click();
  await expect(find("#rosterList button")).toHaveCount(3);
  await find("#rosterList button").filter({ hasText: "House Finch" }).click();
  await expect(find("#cycle")).toHaveText("Resume");
  await find("#quiz").click();
  await find("#hearCall").click();
  await expect(find("#allow")).toBeVisible();
  assert.deepEqual(replays, []);
  await find("#allow").click();
  await expect(find("#verdict")).toContainText("unavailable");
  await expect(find("#choices button:enabled")).toHaveCount(0);
  assert.deepEqual(replays, [["/replay", "POST", token + "/manual/1"]]);
  await find("#closeQuiz").click();
  await find("#sound").click();
  await find("#quiet").click();
  await find("#activity").click();
  await find("#events button").click();
  await expect(find("#allow")).toBeVisible();
  assert.equal(replays.length, 1);
  await find("#allow").click();
  await expect(find("#events button")).toHaveText("Unavailable");
  assert.deepEqual(replays[1], ["/dog-sample", "POST", String(current - 100)]);
  await find('[data-kind="bat"]').click();
  await expect(find("#events")).toContainText("7 pulses");
  await find("#closeActivity").click();
  update = "0.1.1";
  await find("#retry").click();
  await expect(find("#updateNotice")).toHaveText("Update available · 0.1.1");
  await find("#updateNotice").click();
  await expect(find("#updateInfo")).toContainText("No reboot needed");
  await expect(find("#updateInfo")).toContainText("idle");
  await find("#closeUpdate").click();
  await expect(find("#updateInfo")).toBeHidden();
  update = undefined;
  await find("#retry").click();
  await expect(find("#updateNotice")).toBeHidden();
  // An unavailable provider must not take the station down or freeze a stale estimate.
  weatherDown = true;
  await page.clock.fastForward(1810000);
  await expect(find("#sky")).toContainText("As of");
  await page.clock.fastForward(5400000);
  await expect(find("#weather")).toBeHidden();
  await page.goto("about:blank");
  await page.clock.setSystemTime(time);
  await page.goto(url);
  await expect(find("#bird")).toHaveText(wren[2]);
  await expect(find("#weather")).toBeHidden();
  offline = true;
  await find("#retry").click();
  await expect(find("#badge")).toHaveText("Offline");
  await expect(find("#chorus")).toBeHidden();
  await expect(find("#replay")).toBeHidden();
  const callsBeforeDemo = weatherCalls;
  demo = true;
  update = "0.1.1";
  offline = false;
  await page.goto("about:blank");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(url);
  await expect(find("#badge")).toContainText("Demo");
  await expect(find("#footer")).toContainText("Mic off");
  await expect(find("#weatherSource")).toHaveText("Sample");
  assert.equal(weatherCalls, callsBeforeDemo);
  await expect(find("#updateNotice")).toBeVisible();
  await expect(find("#quiz")).toBeHidden();
  assert.equal(
    await page.evaluate(() => document.documentElement.scrollWidth),
    390,
  );
  assert.deepEqual(errors, []);
  console.log(
    "Browser checks passed for backgrounds, rotation, overlapping calls, replay permissions and demo mode.",
  );
} finally {
  await browser.close();
}
