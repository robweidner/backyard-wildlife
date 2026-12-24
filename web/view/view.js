// Draws a station's feed. It does not know where the feed comes from:
// home.js and cloud.js each supply a source, so both pages look the same.
const DAY = 86400;
const CLIP_BYTES = 192044;
const CLIP_HEADER =
  "5249464624ee020057415645666d74201000000001000100007d000000fa0000020010006461746100ee0200";
const KEPT_CLIPS = 8;
const STATES = {
  listening: "Listening",
  paused: "Paused",
  checking: "Checking the microphone",
  offline: "Station offline",
};

/** Makes an element. Strings always become text, never HTML. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && typeof value !== "string") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child != null));
  return node;
}

/** An error reply from the station or the service. */
export class Refused extends Error {
  constructor(status, code, wait) {
    super(code);
    this.status = status;
    this.code = code;
    this.wait = wait;
  }
  static async from(response) {
    const body = await response.json().catch(() => null);
    const error = body?.error;
    return new Refused(
      response.status,
      typeof error?.code === "string" ? error.code : "unavailable",
      Number(error?.retry_after_s) || 0,
    );
  }
}

/** Shows one message at a time in a dialog and returns the chosen answer. */
export function ask({ title, body = [], fields = [], yes = "OK", no = "Cancel" }) {
  return new Promise((resolve) => {
    const form = el(
      "form",
      { method: "dialog" },
      el("h2", { id: "ask-title" }, title),
      ...body.map((line) => (typeof line === "string" ? el("p", {}, line) : line)),
      ...fields,
      el(
        "div",
        { class: "row" },
        no && el("button", { type: "button", onclick: () => box.close() }, no),
        el("button", { type: "submit", class: "main" }, yes),
      ),
    );
    const box = el("dialog", { "aria-labelledby": "ask-title" }, form);
    const before = document.activeElement;
    let answer = null;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      answer = Object.fromEntries(new FormData(form));
      box.close();
    });
    box.addEventListener("close", () => {
      box.remove();
      if (before?.isConnected) before.focus();
      resolve(answer);
    });
    document.body.append(box);
    box.showModal();
  });
}

export function field(label, props) {
  return el("label", {}, label, el("input", { required: true, ...props }));
}

export function ago(seconds) {
  const minutes = Math.floor(Math.max(0, seconds) / 60);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return minutes + " min ago";
  const hours = Math.floor(minutes / 60);
  return hours + (hours === 1 ? " hour ago" : " hours ago");
}

const text = (value, most) =>
  typeof value === "string" ? value.slice(0, most) : "";

/** Keeps only the parts of a feed this page understands. */
export function readFeed(data) {
  if (data?.v !== 1 || !Number.isFinite(data.now) || !Array.isArray(data.sightings))
    throw new Refused(0, "unavailable", 0);
  const seen = new Set();
  const sightings = data.sightings
    .slice(-150)
    .filter((s) => {
      const fine =
        /^[0-9a-f]{32}$/.test(s?.id) &&
        !seen.has(s.id) &&
        Number.isFinite(s.at) &&
        typeof s.species === "string" &&
        data.now - s.at < DAY;
      if (fine) seen.add(s.id);
      return fine;
    })
    .map((s) => ({
      id: s.id,
      at: s.at,
      species: text(s.species, 80),
      name: text(s.name, 80) || text(s.species, 80),
      clip: ["ready", "removed"].includes(s.clip) ? s.clip : "none",
    }));
  const station = data.station ?? {};
  return {
    now: data.now,
    clips: data.clips_enabled === true,
    name: text(station.name, 80) || "Station",
    state: Object.hasOwn(STATES, station.state) ? station.state : "checking",
    heard: Number.isFinite(station.last_heard) ? station.last_heard : null,
    sightings,
  };
}

/** Checks a clip and turns its samples into numbers the browser can play. */
export function readClip(buffer) {
  const head = Array.from(new Uint8Array(buffer, 0, Math.min(44, buffer.byteLength)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  if (buffer.byteLength !== CLIP_BYTES || head !== CLIP_HEADER)
    throw new Refused(0, "bad_clip", 0);
  const data = new DataView(buffer, 44);
  const samples = new Float32Array(96000);
  for (let n = 0; n < samples.length; n++)
    samples[n] = data.getInt16(n * 2, true) / 32768;
  return samples;
}

/**
 * source.every     milliseconds between requests
 * source.feed()    resolves to the feed
 * source.clip(id)  resolves to an ArrayBuffer
 * source.lost(err) called when this screen may no longer look
 * source.actions   optional: [{ label, when(sighting), run(sighting) }]
 */
export function watch(root, source) {
  let feed = null;
  let received = 0; // performance.now(), so the device's clock never matters
  let picked = null;
  let timer = null;
  let next = 0; // the earliest time another request is allowed
  let change = 0;
  let failures = 0;
  let busy = false;
  let stopped = false;
  let audio = null;
  let playing = null;
  let wanted = null;
  const clips = new Map();
  const rows = new Map();

  const state = el("p", { class: "state", role: "status" }, "Connecting…");
  const title = el("h1", {}, "Station");
  const photo = el("img", { alt: "", hidden: true });
  const blank = el("div", { class: "blank", "aria-hidden": "true" });
  const heading = el("h2", {});
  const latin = el("p", { class: "latin" });
  const when = el("p", { class: "when" });
  const note = el("p", { class: "note" });
  const credit = el("p", { class: "credit" });
  const play = el("button", { class: "main", type: "button" }, "Play sound");
  play.addEventListener("click", () => {
    pick(play.dataset.id);
    toggle(play.dataset.id);
  });
  const extra = el("div", { class: "row" });
  const sound = el("p", { class: "sound", role: "status" });
  const hero = el(
    "section",
    { class: "hero", "aria-label": "Selected bird", hidden: true },
    el("div", { class: "photo" }, blank, photo),
    el("div", { class: "words" }, heading, latin, when, play, sound, note, extra, credit),
  );
  const list = el("ul", { class: "birds" });
  const empty = el("p", { class: "empty", hidden: true }, "No birds in the last 24 hours.");
  root.replaceChildren(
    el("header", { class: "top" }, title, state),
    el(
      "main",
      {},
      hero,
      el("section", { class: "recent", "aria-label": "Last 24 hours" }, el("h2", {}, "Last 24 hours"), empty, list),
    ),
    el("p", { class: "caveat" }, "Bird names are predictions from sound, not confirmed observations."),
  );

  const clock = () => feed.now + (performance.now() - received) / 1000;
  const find = (id) => feed?.sightings.find((s) => s.id === id);
  const playable = (s) => Boolean(feed?.clips && s?.clip === "ready");

  function drop(id) {
    clips.delete(id);
    if (wanted === id) wanted = null;
    if (playing?.id === id) halt();
  }
  function halt() {
    const old = playing;
    playing = null;
    try {
      old?.node.stop();
    } catch {
      // It had already ended.
    }
  }

  async function toggle(id) {
    sound.textContent = "";
    if (playing?.id === id || wanted === id) {
      wanted = null;
      halt();
      return draw();
    }
    halt();
    if (!playable(find(id))) return;
    wanted = id;
    // Phones allow sound only when it is started inside the tap itself.
    audio ??= new (window.AudioContext ?? window.webkitAudioContext)();
    audio.resume();
    draw();
    try {
      if (!clips.has(id)) {
        const samples = readClip(await source.clip(id));
        // The owner may have deleted it while it was on its way.
        if (stopped || !playable(find(id))) return;
        const buffer = audio.createBuffer(1, samples.length, 32000);
        buffer.copyToChannel(samples, 0);
        clips.set(id, buffer);
        if (clips.size > KEPT_CLIPS) clips.delete(clips.keys().next().value);
      }
      if (wanted !== id) return;
      const node = audio.createBufferSource();
      node.buffer = clips.get(id);
      node.connect(audio.destination);
      playing = { id, node };
      node.onended = () => {
        if (playing?.node === node) playing = null;
        draw();
      };
      node.start();
    } catch (error) {
      if (error.status === 401) return lose(error);
      if (picked === id)
        sound.textContent =
          error.status === 404
            ? "This sound has been removed."
            : error.status === 429
              ? "Too many sounds in a short time. Wait a moment, then try again."
              : "The sound could not be played.";
    } finally {
      if (wanted === id) wanted = null;
      draw();
    }
  }

  function pick(id) {
    picked = id;
    sound.textContent = "";
    draw();
    if (hero.getBoundingClientRect().top < 0) hero.scrollIntoView();
  }

  function row(s) {
    const old = rows.get(s.id);
    if (old) return old;
    const age = el("span", { class: "age" });
    const open = el(
      "button",
      { class: "bird", type: "button", onclick: () => pick(s.id) },
      el("span", { class: "name" }),
      age,
    );
    const listen = el("button", { class: "listen", type: "button" });
    listen.addEventListener("click", () => {
      pick(s.id);
      toggle(s.id);
    });
    const made = { item: el("li", {}, open, listen), open, age, listen };
    rows.set(s.id, made);
    return made;
  }

  let shown = null; // which bird the extra buttons belong to
  function draw() {
    if (!feed || stopped) return;
    const now = clock();
    const birds = feed.sightings.filter((s) => now - s.at < DAY).reverse();
    const kept = new Set(birds.map((s) => s.id));
    for (const [id, old] of rows) {
      if (kept.has(id)) continue;
      old.item.remove();
      rows.delete(id);
      drop(id);
    }
    for (const id of [...clips.keys(), playing?.id, wanted])
      if (id && !(kept.has(id) && playable(find(id)))) drop(id);
    if (!kept.has(picked)) picked = null;
    title.textContent = feed.name;
    const late = failures > 0 ? "No connection. Last update " + ago(now - feed.now).toLowerCase() : null;
    const heard = feed.heard && now - feed.heard >= 60 ? " · last heard " + ago(now - feed.heard).toLowerCase() : "";
    const status = late ?? STATES[feed.state] + (feed.state === "listening" ? "" : heard);
    if (state.textContent !== status) state.textContent = status;
    state.dataset.state = late ? "offline" : feed.state;
    empty.hidden = birds.length > 0;
    hero.hidden = birds.length === 0;

    birds.forEach((s, n) => {
      const r = row(s);
      r.open.firstChild.textContent = s.name;
      r.age.textContent = ago(now - s.at);
      r.listen.hidden = !playable(s);
      const on = playing?.id === s.id || wanted === s.id;
      r.listen.textContent = on ? "Stop" : "Play";
      r.listen.setAttribute("aria-label", (on ? "Stop " : "Play ") + s.name + ", " + r.age.textContent);
      if (list.children[n] !== r.item) list.insertBefore(r.item, list.children[n] ?? null);
    });

    const bird = find(picked) ?? birds[0];
    for (const [id, r] of rows) r.open.setAttribute("aria-current", String(id === bird?.id));
    if (!bird) {
      shown = null;
      return;
    }
    const guide = Object.hasOwn(window.birdGuide ?? {}, bird.species)
      ? window.birdGuide[bird.species]
      : null;
    heading.textContent = bird.name;
    latin.textContent = bird.species;
    latin.hidden = bird.species === bird.name;
    when.textContent = ago(now - bird.at);
    note.textContent = guide?.description ?? "";
    blank.textContent = bird.name.slice(0, 1);
    photo.hidden = !guide;
    const src = guide ? "guide/" + guide.file : "";
    if (guide && photo.getAttribute("src") !== src) photo.src = src;
    play.hidden = !playable(bird);
    play.textContent =
      playing?.id === bird.id ? "Stop sound" : wanted === bird.id ? "Loading…" : "Play sound";
    play.dataset.id = bird.id;
    const key = bird.id + bird.clip;
    if (shown !== key) {
      shown = key;
      credit.replaceChildren(
        ...(guide
          ? [
              "Reference photo: ",
              el("a", { href: guide.source, target: "_blank", rel: "noopener noreferrer" }, guide.credit),
              " · ",
              el("a", { href: guide.license, target: "_blank", rel: "noopener noreferrer" }, "License"),
            ]
          : []),
      );
      extra.replaceChildren(
        ...(source.actions ?? [])
          .filter((action) => action.when(bird))
          .map((action) =>
            el("button", { type: "button", onclick: () => action.run(bird) }, action.label),
          ),
      );
    }
  }

  function lose(error) {
    stop();
    source.lost(error);
  }

  function plan() {
    clearTimeout(timer);
    if (stopped || document.hidden) return;
    timer = setTimeout(load, Math.max(0, next - performance.now()));
  }

  async function load() {
    if (busy || stopped || document.hidden) return;
    busy = true;
    const asked = performance.now();
    const before = change;
    let wait = source.every;
    try {
      const reply = readFeed(await source.feed());
      if (stopped) return;
      failures = 0;
      // Something was deleted while this reply was on its way, so it is stale.
      if (before !== change) return;
      feed = reply;
      received = performance.now();
    } catch (error) {
      if (stopped) return;
      if ([401, 404, 409, 410].includes(error.status)) return lose(error);
      failures++;
      wait = Math.max(
        (error.wait ?? 0) * 1000,
        Math.min(300000, source.every * 2 ** Math.min(failures, 6)),
      );
      if (!feed) state.textContent = "No connection. Trying again…";
    } finally {
      busy = false;
      next = asked + wait;
      draw();
      plan();
    }
  }

  const visible = () => {
    if (document.hidden) clearTimeout(timer);
    else plan();
  };
  const ticker = setInterval(draw, 15000);
  document.addEventListener("visibilitychange", visible);

  function stop() {
    if (stopped) return;
    stopped = true;
    clearTimeout(timer);
    clearInterval(ticker);
    document.removeEventListener("visibilitychange", visible);
    halt();
    clips.clear();
    feed = null;
    audio?.close();
    root.replaceChildren();
  }

  plan();
  return {
    stop,
    /** Take a deleted sighting or sound off the screen without waiting. */
    forget(id, whole) {
      change++;
      if (!feed) return;
      if (whole) feed.sightings = feed.sightings.filter((s) => s.id !== id);
      else for (const s of feed.sightings) if (s.id === id || id === null) s.clip = "removed";
      draw();
    },
    held: () => [...clips.keys()],
    name: () => feed?.name ?? "Station",
  };
}
