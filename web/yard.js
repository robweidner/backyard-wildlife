"use strict";

// Solar position uses station coordinates and UTC time throughout the year.
// Solar coordinates and hour angle: https://gml.noaa.gov/grad/solcalc/
function yardSun(ms, { latitude, longitude }) {
  const rad = Math.PI / 180;
  const lat = latitude * rad;
  const lon = longitude;
  const days = ms / 86400000 - 10957.5; // since J2000 noon
  const mean = (280.46 + 0.9856474 * days) * rad;
  const anomaly = (357.528 + 0.9856003 * days) * rad;
  const ecliptic =
    mean + rad * (1.915 * Math.sin(anomaly) + 0.02 * Math.sin(2 * anomaly));
  const tilt = (23.439 - 0.0000004 * days) * rad;
  const dec = Math.asin(Math.sin(tilt) * Math.sin(ecliptic));
  const ra = Math.atan2(
    Math.cos(tilt) * Math.sin(ecliptic),
    Math.cos(ecliptic),
  );
  const hour = rad * (280.46061837 + 360.98564736629 * days + lon) - ra;
  const elevation =
    Math.asin(
      Math.sin(lat) * Math.sin(dec) +
        Math.cos(lat) * Math.cos(dec) * Math.cos(hour),
    ) / rad;
  const morning = Math.sin(hour) < 0;
  // Civil twilight starts/ends at -6°. Center the sunrise/set glow on -0.833°.
  let phase = "Day";
  if (elevation < -6) phase = "Night";
  else if (elevation < -2.333) phase = morning ? "Dawn" : "Dusk";
  else if (elevation < 0.667) phase = morning ? "Sunrise" : "Sunset";
  function fade(start, end) {
    const t = Math.max(0, Math.min(1, (elevation - start) / (end - start)));
    return t * t * (3 - 2 * t);
  }
  return {
    phase,
    // Fade the base scene into each relight, with no change of viewpoint.
    dawn: morning ? fade(-11, -5.5) : 0,
    dusk: morning ? 0 : fade(-11, -5.5),
    sunset: fade(-5, -0.9),
    noon: fade(2, 22),
    morningGlow: morning ? fade(-5, 0) * (1 - fade(0, 18)) : 0,
    sky: fade(16, 58),
    daylight: fade(-8, 15),
    twilight: fade(-12, -2) * (1 - fade(0, 18)),
    sunX: 0.5 + 0.29 * Math.sin(hour),
    sunY: Math.max(0.17, 0.59 - elevation / 135),
  };
}

function startYard(config) {
  function updateSun() {
    const sun = yardSun(Date.now(), config);
    $("phase").textContent = sun.phase;
    for (const [name, value] of Object.entries(sun)) {
      if (name !== "phase")
        document.documentElement.style.setProperty(
          "--" + name,
          value.toFixed(4),
        );
    }
  }

  const phase = document.createElement("span");
  phase.id = "phase";
  $("place").append(phase);
  updateSun();
  setInterval(updateSun, 15000);

  async function get(path, stamp) {
    const response = await fetch(path, {
      method: stamp ? "POST" : "GET",
      headers: stamp ? { ...headers, "X-Dog-Sample": String(stamp) } : headers,
      cache: "no-store",
      credentials: "omit",
      mode: "same-origin",
      redirect: "error",
      signal: AbortSignal.timeout(stamp ? 4500 : 12000),
    });
    if (!response.ok) throw Error("Yard unavailable");
    return response;
  }

  async function loadPhoto(name) {
    const jpeg = name === "sunset";
    const blob = await (await get(name + (jpeg ? ".jpg" : ".png"))).blob();
    if (blob.type !== (jpeg ? "image/jpeg" : "image/png"))
      throw Error("Invalid photo");
    const src = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
    const photo = new Image();
    photo.alt = "";
    photo.className = "yardImage " + name;
    photo.src = src;
    await photo.decode();
    document.querySelector(".scene").append(photo);
    $("back").append(photo.cloneNode());
  }
  // Use the base photo throughout the day when optional relights are absent.
  // Never put a filename from a configuration file directly into a request.
  async function prepare() {
    const names = ["sunset", "noon", "night", "dawn", "dusk"];
    for (const name of names) {
      if (!config.photos?.includes(name)) continue;
      try {
        await loadPhoto(name);
        document.documentElement.classList.add("has-" + name);
      } catch {
        // A missing or invalid photo leaves the built-in landscape visible.
      }
    }
  }
  prepare();

  const button = document.createElement("button");
  button.id = "activity";
  button.textContent = "Activity";
  button.setAttribute("aria-haspopup", "dialog");
  $("showPatio").before(button);
  const dialog = document.createElement("dialog");
  dialog.id = "activityLog";
  dialog.setAttribute("aria-labelledby", "activityTitle");
  dialog.innerHTML = `
    <div class="line">
      <div>
        <div class="over">Last 24 hours · Local time</div>
        <h2 id="activityTitle">Wildlife activity</h2>
      </div>
      <button id="closeActivity">Close</button>
    </div>
    <div id="kinds" role="group" aria-label="Sound events">
      <button data-kind="dog">Dogs <strong>…</strong></button>
      <button data-kind="squirrel">Squirrels <strong>…</strong></button>
      <button data-kind="bat">Bats <strong>…</strong></button>
    </div>
    <p id="monitor" role="status">Checking microphone…</p>
    <ol id="events"></ol>
    <div class="help" id="explain"></div>`;
  document.body.append(dialog);
  button.onclick = () => {
    sound.stop();
    dialog.showModal();
    activity = bats = null;
    render();
    pollActivity();
  };
  $("closeActivity").onclick = () => dialog.close();
  document.addEventListener(
    "keydown",
    (event) => {
      if (dialog.open) event.stopPropagation();
    },
    true,
  );

  let request = 0,
    kind = "dog",
    playing,
    audio,
    activity,
    bats;
  const kinds = [...$("kinds").children];
  for (const tab of kinds)
    tab.onclick = () => {
      stopSample();
      kind = tab.dataset.kind;
      render();
    };
  const descriptions = {
    dog: "Likely dog sounds up to 15 seconds apart count as one event. When available, three-second samples may include nearby voices.",
    squirrel:
      "Experimental · Gray and red squirrel calls up to 15 seconds apart count as one event. Other species and quiet calls can be missed.",
    bat: "Possible passes with repeated sweeps at 19–45 kHz. The mic can miss calls or pick up other sounds. No bat audio is saved.",
  };
  function stopSample() {
    if (!playing) return;
    playing.source?.stop();
    playing.button.textContent = "Play";
    playing = null;
  }
  dialog.onclose = () => {
    request++;
    stopSample();
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopSample();
  });
  async function sample(button, stamp) {
    const same = playing?.button === button;
    stopSample();
    if (same || !dialog.open || !button.isConnected || document.hidden) return;
    const op = { button };
    playing = op;
    button.textContent = "Stop";
    const start = performance.now();
    try {
      audio ??= new AudioContext();
      await audio.resume();
      if (playing !== op) return;
      const response = await get("dog-sample", stamp);
      if (response.headers.get("content-type") !== "audio/wav") throw Error();
      const bytes = await response.arrayBuffer();
      if (!bytes.byteLength || bytes.byteLength > 300000) throw Error();
      const buffer = await audio.decodeAudioData(bytes);
      if (playing !== op) return;
      if (
        performance.now() - start > 6000 ||
        !dialog.open ||
        document.hidden ||
        buffer.duration > 3.1
      )
        throw Error();
      op.source = audio.createBufferSource();
      op.source.buffer = buffer;
      op.source.connect(audio.destination);
      op.source.onended = () => {
        if (playing === op) stopSample();
      };
      op.source.start();
    } catch {
      if (playing === op) {
        stopSample();
        button.textContent = "Unavailable";
      }
    }
  }

  function render() {
    const groups = {
      dog: activity?.events.filter((row) => row[0] === "dog"),
      squirrel: activity?.events.filter((row) => row[0] === "squirrel"),
      bat: bats?.events,
    };
    for (const tab of kinds) {
      tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
      tab.firstElementChild.textContent =
        groups[tab.dataset.kind]?.length ?? "–";
    }
    const data = kind === "bat" ? bats : activity;
    const events = groups[kind];
    const live = data?.online && $("status").classList.contains("live");
    const recent = data?.last && Date.now() / 1000 - data.last < 30;
    $("monitor").textContent = config.demo
      ? "Sample activity · Mic off"
      : !live
        ? "Monitoring unavailable"
        : !recent
          ? "Waiting for clear audio"
          : (kind === "bat" ? "Listening · 96 kHz mic" : "Listening") +
            " · Last checked " +
            clock.format(data.last * 1000);
    $("explain").textContent = descriptions[kind];
    const list = $("events");
    const key = JSON.stringify([kind, events, live]);
    if (list.dataset.updated === key) return;
    list.dataset.updated = key;
    stopSample();
    list.replaceChildren();
    list.scrollTop = 0;
    if (!events) list.textContent = "History unavailable";
    else if (!events.length)
      list.textContent =
        "No likely " +
        { dog: "dog sounds", squirrel: "squirrel calls", bat: "bat passes" }[
          kind
        ] +
        " logged in the last 24 hours.";
    for (const row of events || []) {
      const li = document.createElement("li");
      const details = document.createElement("span");
      if (kind === "bat") {
        const [stamp, pulses, khz] = row;
        details.textContent = pulses + " pulses · " + khz + " kHz";
        li.append(time(stamp), details);
      } else {
        const [, stamp, , windows, playable] = row;
        details.textContent = windows + (windows === 1 ? " match" : " matches");
        li.append(time(stamp), details);
        if (playable && live) {
          const play = document.createElement("button");
          play.textContent = "Play";
          play.onclick = () => sound.ask(() => sample(play, stamp));
          li.append(play);
        }
      }
      list.append(li);
    }
  }
  async function pollActivity() {
    if (!dialog.open) return;
    const revision = ++request;
    const result = await Promise.all(
      ["wildlife", "bat-watch"].map((path) =>
        get(path)
          .then((r) => r.json())
          .catch(() => null),
      ),
    );
    if (request !== revision || !dialog.open || document.hidden) return;
    [activity, bats] = result;
    render();
  }
  setInterval(pollActivity, 6000);
}
