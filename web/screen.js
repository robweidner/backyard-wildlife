"use strict";
const $ = (id) => document.getElementById(id);
let config;
const image = new Image();
image.id = "photo";
image.alt = "";
$("portrait").prepend(image);
const key = location.hash.slice(1);
const headers = { Authorization: "Bearer " + key };
history.replaceState(null, "", "/");
const fmt = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});
const time = (stamp) => fmt.format(stamp * 1000);
const clock = new Intl.DateTimeFormat(undefined, {
  hour: "numeric",
  minute: "2-digit",
});
function tick() {
  $("time").textContent = clock.format(new Date());
}
tick();
setInterval(tick, 10000);
const panel = $("panel"),
  guidePanel = $("guide"),
  patio = $("patio");
let rows = [],
  picked,
  card = 0,
  rotation,
  revision = 0,
  refresh,
  expiry,
  controller;
let packet,
  notice = "",
  footer = "";
const sound = createSound({
  headers,
  selectClip: (row) => {
    const current = picked || chorus.current || rows.at(-1);
    if (!picked && chorus.current?.[1] === row[1]) return;
    if (current?.[0] !== row[0] || current?.[1] !== row[1]) select(row);
  },
  canAuto: () => !document.querySelector("dialog[open]") && !picked,
  announce: (value) => {
    notice = value;
    $("footer").textContent = value || footer;
  },
});
const isBackground = (row) =>
  packet?.background?.some(
    ([stamp, taxon]) => row[0] === stamp && row[1] === taxon,
  );
const coMatches = (row) =>
  rows
    .filter(([stamp, taxon]) => stamp === row[0] && taxon !== row[1])
    .map((other) => other[2]);
const chorus = window.createChorus({ sound, draw, isBackground });
const updateNotice = $("updateNotice");
const updateDialog = $("updateInfo");
updateNotice.onclick = () => updateDialog.showModal();
$("closeUpdate").onclick = () => updateDialog.close();
function showUpdate(version) {
  const valid =
    typeof version === "string" &&
    /^(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}$/.test(version);
  updateNotice.hidden = !valid;
  if (!valid) updateDialog.close();
  const title = valid ? "Update available · " + version : "";
  if (updateNotice.textContent !== title)
    updateNotice.textContent = $("updateTitle").textContent = title;
}
$("full").hidden = !document.fullscreenEnabled;
$("full").onclick = () =>
  document.fullscreenElement
    ? document.exitFullscreen()
    : document.documentElement.requestFullscreen();
document.addEventListener(
  "fullscreenchange",
  () =>
    ($("full").textContent = document.fullscreenElement
      ? "Exit full screen"
      : "Full screen"),
);

function draw() {
  const feature = chorus.render(rows, picked, !!packet);
  const row = picked || feature?.row || rows.at(-1);
  const guide = window.birdGuide[row?.[1]];
  $("when").textContent =
    feature?.when ??
    (row
      ? (picked ? "Logbook" : "Latest match") + " · " + time(row[0])
      : "In the garden");
  $("bird").textContent = row?.[2] || "Waiting for birds";
  const matches = rows.filter((r) => r[1] === row?.[1]).length;
  $("count").textContent =
    feature?.count ??
    (rows.length
      ? matches +
        (matches === 1 ? " match" : " matches") +
        " for this bird · " +
        new Set(rows.map((e) => e[1])).size +
        " species matched"
      : "");
  if (row) {
    const others = coMatches(row);
    const background = isBackground(row);
    if (background) $("count").textContent += " · Background match";
    if (others.length)
      $("count").textContent +=
        (background ? " with " : " · Heard with ") +
        (others.length === 1 ? others[0] : others.length + " others");
  }
  $("log").hidden = !rows.length;
  $("info").hidden = !row;
  $("portrait").hidden = !guide;
  $("log").textContent = picked ? "Back to live" : "Logbook";
  if (!guide) {
    $("detailTopic").textContent = "";
    $("photo").removeAttribute("src");
    $("photo").alt = $("credit").textContent = "";
    $("fact").textContent = row
      ? "This bird is outside the illustrated guide."
      : "When a call matches, you’ll see the species here.";
    return;
  }
  const notes = [["Field notes", guide.description], ...guide.facts];
  if (feature) notes.unshift(...notes.splice(1, 1));
  const [topic, text] = notes[(feature?.fact ?? card) % notes.length];
  if ($("fact").textContent !== text) {
    $("detailTopic").textContent = topic;
    $("fact").textContent = text;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      $("detail").animate([{ opacity: 0.25 }, { opacity: 1 }], {
        duration: 650,
        easing: "ease-out",
      });
  }
  const src = "guide/" + guide.file;
  if ($("photo").getAttribute("src") !== src) $("photo").src = src;
  $("photo").alt = "Reference photo of " + row[2];
  $("credit").textContent = "Reference photo · " + guide.credit;
}
function rotate() {
  clearInterval(rotation);
  rotation = setInterval(() => {
    if (
      !document.hidden &&
      !document.querySelector("dialog[open]") &&
      !chorus.cycling &&
      !$("portrait").hidden
    ) {
      card++;
      draw();
    }
  }, 20000);
}
let selected,
  factIndex = 0,
  bySpecies = true;
const sameEvent = (a, b) => a[0] === b[0] && a[1] === b[1];

function ranked() {
  // One row per species. Repeated calls are ordered by their latest timestamp.
  const groups = new Map();
  for (const row of rows) {
    const previous = groups.get(row[1]);
    groups.set(row[1], { row, count: (previous?.count || 0) + 1 });
  }
  return [...groups.values()].sort(
    (a, b) =>
      b.count - a.count ||
      b.row[0] - a.row[0] ||
      a.row[2].localeCompare(b.row[2]),
  );
}
function showInfo(row) {
  if (!row) return;
  selected = row;
  factIndex = 0;
  updateInfo();
  if (!guidePanel.open) {
    guidePanel.showModal();
    ($("playMatch").hidden
      ? $("next").hidden
        ? $("closeGuide")
        : $("next")
      : $("playMatch")
    ).focus();
  }
}
function updateInfo() {
  const [at, id, name] = selected;
  const guide = window.birdGuide[id];
  const count = rows.filter((row) => row[1] === id).length;
  const playable = sound.available(selected);
  $("matchTime").textContent =
    (config.demo
      ? "Sample"
      : isBackground(selected)
        ? "Background match"
        : "Match") +
    " · " +
    time(at);
  $("species").textContent = name;
  $("evidence").textContent =
    count +
    (count === 1 ? " match" : " matches") +
    (playable ? " · Recorded in your yard" : " · No recording for this call");
  $("playMatch").hidden = !playable;
  const others = coMatches(selected);
  if (others.length)
    $("evidence").textContent +=
      ". BirdNET also matched " +
      others.join(", ") +
      " in the same three seconds.";
  $("nextBird").hidden = $("prevBird").hidden = ranked().length < 2;
  $("next").hidden = !guide?.facts?.length;
  $("guidePhoto").hidden = !guide;
  const notes = guide
    ? [["Field notes", guide.description], ...guide.facts]
    : [["Field notes", "This bird is outside the illustrated guide."]];
  const [topic, text] =
    notes[((factIndex % notes.length) + notes.length) % notes.length];
  $("topic").textContent = topic;
  $("note").textContent = text;
  if (guide) {
    const src = "guide/" + guide.file;
    if ($("preview").getAttribute("src") !== src) $("preview").src = src;
    $("preview").alt = "Reference photo of " + name;
    $("source").textContent =
      "Photo · " + guide.credit + " · Wikimedia Commons";
  } else {
    $("preview").removeAttribute("src");
    $("preview").alt = $("source").textContent = "";
  }
}
function moveBird(step) {
  const birds = ranked();
  const i = birds.findIndex((x) => x.row[1] === selected[1]);
  if (birds.length > 1)
    showInfo(birds[(i + step + birds.length) % birds.length].row);
}
function moveFact(step) {
  factIndex += step;
  updateInfo();
}
$("next").onclick = () => moveFact(1);
$("prevBird").onclick = () => moveBird(-1);
$("nextBird").onclick = () => moveBird(1);
$("info").onclick = () => showInfo(picked || chorus.current || rows.at(-1));
$("closeGuide").onclick = () => guidePanel.close();
$("playMatch").onclick = () => {
  const row = selected;
  if (!row || !sound.available(row)) return;
  guidePanel.close();
  select(row);
  $("replay").click();
};
$("retry").hidden = false;
$("retry").onclick = () => {
  clearTimeout(refresh);
  controller?.abort();
  $("badge").textContent = "Reconnecting";
  poll();
};
$("showPatio").onclick = () => patio.showModal();
$("back").onclick = () => patio.close();
patio.onclose = rotate;
function closeLog() {
  panel.close();
  $("list").replaceChildren();
}
$("closeLog").onclick = closeLog;
panel.oncancel = closeLog;
function select(row) {
  sound.stop();
  picked = row;
  sound.update(packet, picked);
  card = 0;
  closeLog();
  draw();
  rotate();
  $("log").focus();
  window.scrollTo(0, 0);
}
function logbook() {
  const focus = document.activeElement?.dataset.match;
  const groups = ranked();
  const counts = new Map(groups.map(({ row, count }) => [row[1], count]));
  const list = bySpecies ? groups.map((x) => x.row) : rows.slice().reverse();
  $("logTitle").textContent = bySpecies ? "Most heard" : "All calls";
  $("logMode").textContent = bySpecies ? "All calls" : "Most heard";
  $("list").replaceChildren(
    ...list.map((row) => {
      const b = document.createElement("button"),
        detail = document.createElement("span");
      b.dataset.match = row[0] + "-" + row[1];
      b.className = "row";
      const guide = window.birdGuide[row[1]];
      if (guide) {
        const image = new Image();
        image.src = "guide/" + guide.file;
        image.alt = "";
        b.append(image);
      }
      const count = counts.get(row[1]),
        total = document.createElement("b");
      detail.textContent = time(row[0]);
      total.textContent = bySpecies
        ? count + (count === 1 ? " match" : " matches")
        : sound.available(row)
          ? "Replay"
          : isBackground(row)
            ? "Background"
            : "Match";
      b.append(row[2] + (sound.available(row) ? " ♪" : ""), detail, total);
      b.onclick = () => showInfo(row);
      return b;
    }),
  );
  if (focus)
    Array.from($("list").children)
      .find((b) => b.dataset.match === focus)
      ?.focus({ preventScroll: true });
}
$("logMode").onclick = () => {
  bySpecies = !bySpecies;
  logbook();
  $("list").scrollTop = 0;
  $("list").firstElementChild?.focus();
};
$("log").onclick = () => {
  if (picked) return select(null);
  bySpecies = true;
  logbook();
  panel.showModal();
  $("list").firstElementChild?.focus();
};
document.addEventListener("keydown", (e) => {
  if (updateDialog.open) return;
  if (document.querySelector("#birdQuiz[open], #roster[open]")) return;
  if (e.ctrlKey || e.metaKey || e.altKey || $("mix").open) return;
  if (guidePanel.open) {
    const action = {
      ArrowUp: () => moveFact(-1),
      ArrowDown: () => moveFact(1),
      ArrowRight: () => moveBird(1),
      ArrowLeft: () => moveBird(-1),
    }[e.key];
    if (action) {
      e.preventDefault();
      action();
    }
    return;
  }
  if (panel.open && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
    e.preventDefault();
    $("logMode").click();
    return;
  }
  if (!panel.open && e.key.toLowerCase() === "p" && !e.repeat) {
    if (patio.open) patio.close();
    else patio.showModal();
    return;
  }
  if (patio.open) return;
  if (e.key === "Escape" && !panel.open && picked) return select(null);
  if (!["ArrowUp", "ArrowLeft", "ArrowDown", "ArrowRight"].includes(e.key))
    return;
  const buttons = Array.from(
    (panel.open ? panel : $("bar")).querySelectorAll("button"),
  ).filter((b) => b.getClientRects().length);
  if (!buttons.length) return;
  e.preventDefault();
  const i = buttons.indexOf(document.activeElement);
  const step = ["ArrowUp", "ArrowLeft"].includes(e.key) ? -1 : 1;
  buttons[i < 0 ? 0 : (i + step + buttons.length) % buttons.length].focus();
});
function clear() {
  showUpdate();
  chorus.clear();
  sound.mute();
  packet = null;
  clearTimeout(expiry);
  rows = [];
  guidePanel.close();
  selected = null;
  $("preview").removeAttribute("src");
  $("preview").alt = "";
  for (const id of [
    "species",
    "topic",
    "note",
    "evidence",
    "source",
    "matchTime",
  ])
    $(id).textContent = "";
  picked = null;
  card = 0;
  closeLog();
  clearInterval(rotation);
  $("status").classList.remove("live");
  draw();
  $("when").textContent = $("footer").textContent = "";
  $("bird").textContent = "Station unavailable";
  $("badge").textContent = "Offline";
  $("fact").textContent =
    "Checking the local station. Reopen the station link if the service has restarted.";
  $("activityLog")?.close();
  if ($("activity")) $("activity").disabled = true;
}
function present(data) {
  const events = data.events;
  if (!picked && rows.at(-1)?.[1] !== events.at(-1)?.[1]) {
    card = 0;
    rotate();
  }
  if (picked && !events.some((r) => r[0] === picked[0] && r[1] === picked[1])) {
    picked = null;
    card = 0;
  }
  if (!events.length) {
    guidePanel.close();
    closeLog();
  }
  const changed =
    JSON.stringify(rows) !== JSON.stringify(events) ||
    JSON.stringify(packet?.clips) !== JSON.stringify(data.clips) ||
    JSON.stringify(packet?.background) !== JSON.stringify(data.background);
  rows = events;
  packet = data;
  showUpdate(data.update);
  sound.update(data, picked);
  if (config.demo || config.clips === false) $("clipStatus").textContent = "";
  if (changed && guidePanel.open) {
    if (rows.some((r) => sameEvent(r, selected))) updateInfo();
    else guidePanel.close();
  }
  if (changed && panel.open) logbook();
  $("status").classList.toggle("live", !config.demo);
  $("activity").disabled = false;
  if (config.demo) $("badge").textContent = "Demo · Simulated";
  footer = config.demo
    ? "Sample matches · Mic off"
    : "Last reading " + clock.format(data.at * 1000);
  $("footer").textContent = notice || footer;
  draw();
  chorus?.listening(data);
}
async function poll() {
  if (document.hidden) return;
  if (!/^[A-Za-z0-9_-]{43}$/.test(key)) {
    clear();
    $("fact").textContent = "Open the local link from your station to connect.";
    return;
  }
  const current = ++revision;
  const start = Date.now();
  const active = new AbortController();
  controller = active;
  const timeout = setTimeout(() => active.abort(), 8500);
  try {
    async function read(path) {
      const res = await fetch(path, {
        signal: active.signal,
        headers,
        redirect: "error",
        cache: "no-store",
        credentials: "omit",
        mode: "same-origin",
      });
      if (
        !res.ok ||
        !res.headers.get("Content-Type")?.startsWith("application/json")
      )
        throw Error("Station unavailable");
      return res.json();
    }
    if (!config) {
      const settings = await read("config");
      if (current !== revision || document.hidden) return;
      if (
        typeof settings.demo !== "boolean" ||
        typeof settings.name !== "string" ||
        !Number.isFinite(settings.latitude) ||
        Math.abs(settings.latitude) > 90 ||
        !Number.isFinite(settings.longitude) ||
        Math.abs(settings.longitude) > 180
      )
        throw Error("Invalid station config");
      config = settings;
      if (!config.demo && config.clips === true) sound.setupMemory();
      $("sound").disabled = false;
      // A box that runs by itself has its settings on its home page, in a window
      // that closes again and learns nothing about this one.
      if (/^http:\/\/127\.0\.0\.1:\d+\/$/.test(config.settings)) {
        $("settings").hidden = false;
        $("settings").onclick = () =>
          window.open(config.settings + "#window", "_blank", "noopener");
      }
      if (typeof config.trouble === "string") {
        $("settings").hidden = false;
        $("settings").textContent = "No settings: why?";
        $("noSettingsWhy").textContent = config.trouble;
        $("settings").onclick = () => $("noSettings").showModal();
        $("closeNoSettings").onclick = () => $("noSettings").close();
      }
      $("place").textContent = config.name;
      startYard(config);
      if (config.weather || config.demo)
        window.startWeather?.(headers, { demo: config.demo });
      if (config.demo || config.clips === false) {
        $("liveOption").hidden = $("chimeOption").hidden = true;
        $("warning").textContent = config.demo
          ? "Demo mode uses simulated matches. The microphone is off."
          : "Recording is off. Enable --clips at startup to replay new calls.";
      }
    }
    const data = await read("matches");
    if (current !== revision || document.hidden) return;
    const now = Date.now(),
      age = now - data.at * 1000;
    const lease = Math.min(20000 - (now - start), 45000 - age);
    if (
      !Number.isInteger(data.at) ||
      age < -5000 ||
      lease <= 0 ||
      !Array.isArray(data.events) ||
      data.events.length > 150
    )
      throw Error();
    clearTimeout(expiry);
    expiry = setTimeout(clear, lease);
    present(data);
  } catch {
    if (current === revision) clear();
  } finally {
    clearTimeout(timeout);
    if (current === revision && !document.hidden)
      refresh = setTimeout(poll, Math.max(1100, 1800 - (Date.now() - start)));
  }
}
function suspend() {
  revision++;
  clearTimeout(refresh);
  controller?.abort();
  clear();
}
window.addEventListener("pagehide", suspend);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    suspend();
    poll();
  }
});
document.addEventListener("visibilitychange", () => {
  suspend();
  if (!document.hidden) poll();
});
poll();
