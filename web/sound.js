"use strict";
// Live calls arrive already mixed with the station's optional cue and fades.
function createSound({ headers, canAuto, announce, selectClip }) {
  const el = (id) => document.getElementById(id);
  const mix = el("mix"),
    warning = el("warning"),
    replay = el("replay");
  let ctx,
    bus,
    beat = 0,
    timer,
    active,
    allowed = false,
    auto = false,
    cue = true,
    memory,
    pendingAuto = false;
  let byEvent = new Map(),
    previous,
    target,
    pending,
    enabledAt = 0;
  const ref = (row) => row && byEvent.get(row[0] + "/" + row[1]);
  const available = (row) => !!ref(row);
  const privacy = warning.textContent;
  function audio() {
    if (!ctx) {
      ctx = new AudioContext();
      bus = ctx.createGain();
      bus.gain.value = 0;
      bus.connect(ctx.destination);
      ctx.onstatechange = render;
    }
    if (ctx.state !== "running") ctx.resume().catch(render);
    return ctx;
  }
  // A synthetic test must never request a recording or grant auto-play consent.
  const test = document.documentElement.hasAttribute("data-yard")
    ? document.createElement("button")
    : null;
  let tone, testing;
  function cancelTest() {
    testing?.abort();
    testing = null;
    tone?.stop();
    tone = null;
    if (test) {
      test.textContent = "Test speaker";
      test.disabled = false;
    }
  }
  if (test) {
    test.id = "speakerTest";
    test.textContent = "Test speaker";
    test.setAttribute("aria-live", "polite");
    el("done").before(test);
    el("liveOption").querySelector("small").textContent =
      "Play new recordings only. Possible calls stay quiet.";
    el("chimeOption").firstElementChild.textContent =
      "Chime before a recording";
    test.onclick = async () => {
      if (test.disabled || document.hidden) return;
      const request = new AbortController();
      testing = request;
      test.disabled = true;
      test.textContent = "Checking…";
      stop();
      try {
        const context = audio();
        const deadline = setTimeout(() => request.abort(), 1800);
        try {
          await context.resume();
          if (request.signal.aborted) throw Error();
          const res = await fetch("speaker-test", {
            method: "POST",
            headers,
            mode: "same-origin",
            credentials: "omit",
            cache: "no-store",
            redirect: "error",
            signal: request.signal,
          });
          if (
            request.signal.aborted ||
            res.status !== 204 ||
            context !== ctx ||
            context.state !== "running" ||
            !mix.open ||
            document.hidden
          )
            throw Error();
        } finally {
          clearTimeout(deadline);
        }
        const source = context.createOscillator(),
          gain = context.createGain();
        const start = context.currentTime + 0.12;
        source.frequency.value = 523.25;
        source.frequency.setValueAtTime(659.25, start + 0.34);
        for (const t of [start, start + 0.34]) {
          gain.gain.setValueAtTime(0, t);
          gain.gain.linearRampToValueAtTime(0.085, t + 0.03);
          gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.31);
        }
        source.connect(gain).connect(context.destination);
        test.textContent = "Playing…";
        source.onended = () => {
          gain.disconnect();
          if (testing !== request) return;
          tone = testing = null;
          test.textContent = "Test speaker";
          test.disabled = false;
        };
        tone = source;
        source.start(start);
        source.stop(start + 0.68);
      } catch {
        if (testing !== request) return;
        testing = null;
        test.textContent = "Retry test";
        test.disabled = false;
      }
    };
  }
  function volume() {
    if (bus)
      bus.gain.setTargetAtTime(
        timer ? (active ? 0.008 : 0.18) : 0,
        ctx.currentTime,
        0.14,
      );
  }
  function chord() {
    if (document.hidden || !timer || ctx?.state !== "running") return;
    const notes = [
      [196, 293.66, 369.99, 440],
      [164.81, 246.94, 293.66, 392],
      [130.81, 196, 293.66, 329.63],
      [146.83, 220, 293.66, 369.99],
    ][beat++ % 4];
    notes.forEach((freq, i) => {
      const osc = ctx.createOscillator(),
        env = ctx.createGain(),
        t = ctx.currentTime + i * 0.64;
      osc.frequency.value = freq;
      env.gain.setValueAtTime(0, t);
      env.gain.linearRampToValueAtTime(0.105, t + 1.5);
      env.gain.exponentialRampToValueAtTime(0.0001, t + 7);
      osc.connect(env).connect(bus);
      osc.start(t);
      osc.stop(t + 7.1);
    });
  }
  function toggle(id, on) {
    el(id).textContent = on ? "On" : "Off";
    el(id).setAttribute("aria-pressed", String(on));
  }
  function blocked() {
    return (auto || timer) && ctx?.state !== "running";
  }
  function render() {
    el("allow").textContent =
      pendingAuto && memory?.enabled
        ? "Allow and remember"
        : "Allow calls this visit";
    el("sound").textContent = blocked()
      ? "Tap for sound"
      : test
        ? auto
          ? timer
            ? "Calls + piano"
            : "Calls on"
          : timer
            ? "Piano on"
            : "Sound"
        : timer || auto
          ? "Sound on"
          : "Sound";
    if (memory?.failed) el("sound").textContent = "Save failed";
    toggle("music", !!timer);
    toggle("auto", auto);
    toggle("chime", cue);
    replay.hidden = !target && !active;
    replay.textContent = active ? "Stop" : "Replay";
    replay.title = target ? "From your yard · " + target[2] : "";
  }
  function stop() {
    const op = active;
    active = null;
    op?.controller.abort();
    if (op?.source) {
      const t = ctx.currentTime;
      op.gain.gain.setValueAtTime(1, t);
      op.gain.gain.linearRampToValueAtTime(0, t + 0.055);
      op.source.stop(t + 0.06);
    }
    volume();
    render();
    announce("");
    op?.quiz?.("stopped");
  }
  function mute(suspend = true) {
    if (suspend) memory?.suspend();
    cancelTest();
    clearInterval(timer);
    timer = null;
    auto = allowed = false;
    previous = pending = target = null;
    byEvent.clear();
    el("allow").hidden = true;
    mix.close();
    stop();
    if (ctx) {
      ctx.onstatechange = null;
      ctx.close().catch(() => {});
    }
    ctx = bus = null;
  }
  async function play(row, kind, quiz) {
    const id = ref(row);
    if (
      active ||
      document.hidden ||
      !(kind === "auto" ? auto : allowed) ||
      !id
    ) {
      quiz?.("unavailable");
      return;
    }
    const op = { controller: new AbortController(), row, id, kind, quiz };
    active = op;
    render();
    const context = audio();
    const limit = setTimeout(() => op.controller.abort(), 8000);
    try {
      const res = await fetch("replay", {
        method: "POST",
        cache: "no-store",
        mode: "same-origin",
        credentials: "omit",
        redirect: "error",
        headers: {
          ...headers,
          "X-Birds-Clip": id + "/" + kind + "/" + Number(cue),
        },
        signal: op.controller.signal,
      });
      if (
        !res.ok ||
        res.headers.get("content-type") !== "audio/wav" ||
        Number(res.headers.get("content-length")) > 384000
      )
        throw Error();
      const bytes = await res.arrayBuffer();
      if (!bytes.byteLength || bytes.byteLength > 384000) throw Error();
      const clip = await context.decodeAudioData(bytes);
      if (active !== op) return;
      if (
        op.controller.signal.aborted ||
        document.hidden ||
        context.state !== "running" ||
        clip.duration > 8 ||
        (kind === "auto" &&
          (!auto || !canAuto() || Date.now() - row[0] * 1000 >= 12000))
      )
        throw Error();
      op.source = context.createBufferSource();
      op.gain = context.createGain();
      op.source.buffer = clip;
      op.source.connect(op.gain).connect(context.destination);
      volume();
      if (!quiz) announce("From your yard · " + row[2]);
      op.source.onended = () => {
        op.gain.disconnect();
        if (op === active) {
          active = null;
          volume();
          render();
          announce("");
          quiz?.("ended");
        }
      };
      op.source.start(context.currentTime + 0.1);
      quiz?.("playing");
    } catch {
      if (active === op) {
        stop();
        if (quiz) quiz("unavailable");
        else announce("Clip unavailable");
      }
    } finally {
      clearTimeout(limit);
    }
  }
  function ask(action, automatic = false) {
    if (allowed && !(automatic && memory?.enabled)) return action();
    pendingAuto = automatic;
    render();
    pending = action;
    warning.textContent = privacy;
    el("allow").hidden = false;
    if (!mix.open) mix.showModal();
    el("allow").focus();
  }
  el("allow").onclick = () => {
    if (!pending) return;
    if (!(pendingAuto && memory?.enabled)) allowed = true;
    const action = pending;
    pending = null;
    mix.close();
    action();
  };
  mix.onclose = () => {
    cancelTest();
    pending = null;
    el("allow").hidden = true;
  };
  el("done").onclick = () => mix.close();
  el("sound").onclick = () => {
    if (blocked()) audio();
    mix.showModal();
  };
  function music(on) {
    if (on && !timer) {
      audio();
      timer = setInterval(chord, 6700);
      chord();
    } else if (!on) {
      clearInterval(timer);
      timer = null;
    }
    volume();
  }
  function restore({ auto: calls, music: piano, cue: chime }) {
    cue = chime;
    enabledAt = Date.now();
    auto = calls;
    if (auto) audio();
    music(piano);
    render();
  }
  function changed() {
    memory?.save();
    render();
  }
  el("music").onclick = () => {
    music(!timer);
    changed();
  };
  el("auto").onclick = () => {
    if (auto) {
      auto = false;
      if (active?.kind === "auto") stop();
      changed();
    } else
      ask(() => {
        audio();
        enabledAt = Date.now();
        auto = true;
        changed();
      }, true);
  };
  el("chime").onclick = () => {
    cue = !cue;
    changed();
  };
  el("quiet").onclick = () => {
    const before = { byEvent, previous, target };
    mute(false);
    ({ byEvent, previous, target } = before);
    memory?.save(true);
    render();
  };
  replay.onclick = () => {
    if (active) return stop();
    const row = target;
    if (row) {
      selectClip(row);
      ask(() => play(row, "manual"));
    }
  };
  function update(data, chosen) {
    byEvent = new Map(
      (data.clips || []).map(([stamp, taxon, key]) => [
        stamp + "/" + taxon,
        key,
      ]),
    );
    el("clipStatus").textContent = byEvent.size
      ? "Open Logbook and choose a bird marked ♪ to replay its call."
      : "Replay appears when the next bird recording is ready.";
    if (active && ref(active.row) !== active.id) stop();
    target = chosen
      ? available(chosen)
        ? chosen
        : null
      : data.events.findLast(available);
    // A single may follow a recorded match in the same poll.
    const last = target;
    const prev = previous;
    previous = data.at;
    memory?.restore();
    render();
    if (
      auto &&
      ctx?.state === "running" &&
      prev &&
      last &&
      !chosen &&
      canAuto() &&
      last[0] > prev &&
      last[0] * 1000 > enabledAt &&
      Date.now() - last[0] * 1000 < 12000
    )
      play(last, "auto");
  }
  function setupMemory() {
    if (window.createSoundMemory) {
      memory ??= createSoundMemory(
        headers,
        () => ({ music: !!timer, auto, cue }),
        restore,
        render,
      );
    }
  }
  return {
    update,
    setupMemory,
    ask,
    available,
    stop,
    mute,
    get busy() {
      return !!active;
    },
    // Changing the featured bird must never advance the automatic playback cursor.
    focus(row) {
      target = row;
      render();
    },
    quiz(row, current, notify) {
      warning.textContent = privacy;
      ask(() => {
        if (current()) play(row, "manual", notify);
      });
    },
  };
}
