import assert from "node:assert/strict";

const start = new URL("../docs/start/index.html", import.meta.url);
const repo = "https://github.com/robweidner/backyard-wildlife";
const release = repo + "/blob/v0.1.1";
const sourceZip =
  repo + "/releases/download/v0.1.1/backyard-wildlife-v0.1.1-source.zip";
const destinations = [
  repo + "/releases/tag/v0.1.1",
  sourceZip,
  repo + "/issues",
  repo + "/issues/14",
  repo + "/issues/17",
  repo + "/issues/21",
  release + "/README.md#listen-on-a-pi",
  release + "/README.md#privacy-and-storage",
  release + "/README.md#credits-and-terms",
  release + "/web/guide/Credits.txt",
  "https://www.raspberrypi.com/documentation/computers/getting-started.html",
  "https://github.com/birdnet-team/BirdNET-Analyzer#license",
  "https://creativecommons.org/licenses/by-nc-sa/4.0/",
  "https://open-meteo.com/en/terms",
  "https://creativecommons.org/licenses/by/4.0/",
];

export async function checkStartPage(browser) {
  const page = await browser.newPage({ serviceWorkers: "block" });
  const errors = [];
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  // Open the guide directly from a checkout. Never follow an outside link.
  await page.route("**/*", (route) => {
    if (route.request().url().startsWith(new URL(".", start).href))
      return route.continue();
    errors.push("Unexpected request outside the guide");
    return route.abort();
  });
  await page.goto(start.href);
  for (const width of [320, 390, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      width,
    );
  }
  const links = await page.locator("a").evaluateAll((anchors) =>
    anchors.map((a) => {
      if (!a.textContent.trim() && !a.querySelector("img[alt]"))
        throw Error("Unnamed link");
      if (
        a.getAttribute("href")?.startsWith("#") &&
        !document.getElementById(a.hash.slice(1))
      )
        throw Error("Missing section " + a.hash);
      return a.href;
    }),
  );
  assert.deepEqual(
    [...new Set(links.filter((url) => !url.startsWith(start.href + "#")))].sort(),
    [...destinations, new URL("demo.jpg", start).href].sort(),
  );
  for (const section of ["#demo", "#setup"]) {
    assert.equal(await page.locator(`${section} a[href="${sourceZip}"]`).count(), 1);
  }
  const images = await page.locator("img").all();
  assert.ok(images.length);
  for (const image of images) {
    assert.ok(
      await image.evaluate((img) => img.naturalWidth && img.alt.trim()),
    );
  }
  assert.ok(await page.locator("figure img").evaluate(
    (img) => img.closest("a")?.href === img.src && img.naturalWidth >= 1200,
  ));
  const expectedParts = await page.evaluate(() => parts);
  const rows = await page.locator("#parts li").all();
  assert.equal(expectedParts.length, 6);
  assert.equal(rows.length, expectedParts.length);
  for (const [index, row] of rows.entries()) {
    const expected = expectedParts[index];
    const name = await row.locator("h3").innerText();
    assert.ok(name.trim());
    assert.equal(name, expected.name);
    assert.equal(await row.locator(".status").innerText(), "Should work");
    const details = await row.locator("p").allInnerTexts();
    assert.deepEqual(details, [expected.purpose, expected.alternative]);
    assert.ok(details.every((text) => text.trim()));
    const date = row.locator("time");
    const checked = await date.getAttribute("datetime");
    assert.match(checked, /^\d{4}-\d\d-\d\d$/);
    assert.equal(await date.innerText(), checked);
  }
  assert.match(await page.locator("#parts").innerText(), /screen.*optional/i);
  assert.equal(await page.locator("form").count(), 0);
  assert.deepEqual(errors, []);
  await page.close();
}
