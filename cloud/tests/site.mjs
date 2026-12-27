// The real sharing site against the real local service, in a browser.
// Needs cloud/tests/local.sh start and @playwright/test. node cloud/tests/site.mjs
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { chirp, digest, example, newId } from "./shared.mjs";

const { chromium, expect } = createRequire(import.meta.url)("@playwright/test");
const cloud = fileURLToPath(new URL("..", import.meta.url));
const status = JSON.parse(execFileSync("supabase", ["status", "--workdir", cloud, "-o", "json"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }));
assert.match(status.DB_URL, /@127\.0\.0\.1:55422\//, "Only the local service may be tested");
const email = `site-${newId().slice(0, 8)}@example.com`;
const SITE = "http://127.0.0.1:8790";
execFileSync("psql", [status.DB_URL, "-qc", `insert into public.approved_owners (email) values ('${email}'); update public.service set events_gap_s = 0`]);

const dist = mkdtempSync(join(tmpdir(), "yard-chorus-site-"));
execFileSync("python3", [cloud + "site/build.py", "--service", status.API_URL, "--key", status.PUBLISHABLE_KEY, "--out", dist]);
const server = spawn("python3", [cloud + "site/serve.py", "--folder", dist, "--port", "8790"], { stdio: "ignore" });
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL, args: ["--mute-audio"] });
const box = (method, path, body, headers = {}) =>
  fetch(status.API_URL + "/functions/v1/box/v1" + path, {
    method,
    headers: { ...(body instanceof Uint8Array ? {} : { "Content-Type": "application/json" }), ...headers },
    body: body instanceof Uint8Array ? body : JSON.stringify(body),
  });
try {
  const page = await browser.newPage({ viewport: { width: 800, height: 1200 } });
  page.setDefaultTimeout(8000);
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => /Content Security|CORS/.test(line.text()) && problems.push(line.text()));
  page.on("request", (request) => {
    const { origin } = new URL(request.url());
    if (![SITE, status.API_URL].includes(origin)) problems.push("Request to " + origin);
  });
  const started = await (await box("POST", "/link/start", { v: 1 })).json();
  for (let n = 0; ; n++) {
    if (await fetch(SITE).then((r) => r.ok, () => false)) break;
    assert(n < 50, "The site did not start");
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  await page.goto(started.verify_url);
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Email me a code" }).click();
  let code;
  for (let n = 0; !code; n++) {
    assert(n < 80, "No code arrived");
    const { messages } = await (await fetch(`${status.MAILPIT_URL}/api/v1/search?query=${encodeURIComponent("to:" + email)}`)).json();
    if (messages.length) code = (await (await fetch(`${status.MAILPIT_URL}/api/v1/message/${messages[0].ID}`)).json()).HTML.match(/\b\d{6}\b/)[0];
    else await new Promise((resolve) => setTimeout(resolve, 100));
  }
  await page.getByLabel("Six-digit code").fill(code);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("textbox", { name: "Code", exact: true }).fill(started.user_code);
  await page.getByRole("button", { name: "Link this box" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("One step left");

  const linked = await (await box("POST", "/link/poll", { v: 1, device_code: started.device_code })).json();
  const who = { Authorization: "Bearer " + linked.station_key, "X-Station": linked.station_id };
  const now = Math.floor(Date.now() / 1000);
  const id = newId();
  const message = { ...example("events"), sent_at: now, sightings: [{ ...example("events").sightings[0], id, at: now - 5 }] };
  const clip = chirp();
  for (const reply of [
    await box("POST", "/box/confirm", { v: 1 }, who),
    await box("POST", "/box/consent", { ...example("consent"), at: now - 60 }, who),
    await box("POST", "/box/events", message, who),
    await box("PUT", "/box/clips/" + id, clip, { ...who, "Content-Type": "audio/wav", "X-Content-SHA256": digest(clip) }),
  ]) assert(reply.ok, reply.url + " " + reply.status);

  await page.getByRole("link", { name: "See your boxes" }).click();
  await expect(page.locator(".hero h2")).toHaveText("Northern Cardinal");
  await page.getByRole("button", { name: "Play sound" }).click();
  await expect(page.getByRole("button", { name: "Stop sound" })).toBeVisible();
  await page.getByRole("button", { name: "Delete sound" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("button", { name: /Play|Stop/ })).toHaveCount(0);
  await page.getByRole("button", { name: "People and deleting" }).click();
  await page.getByLabel("Email address to invite").fill("friend@example.com");
  await page.getByRole("button", { name: "Invite" }).click();
  await expect(page.locator(".plain li")).toContainText("friend@example.com (invited)");
  await page.getByRole("button", { name: "Delete this box from the site" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("No boxes yet");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Email address")).toBeVisible();
  assert.deepEqual(problems, []);
  console.log("The site works against the local service");
} finally {
  await browser.close();
  server.kill();
  rmSync(dist, { recursive: true, force: true });
}
