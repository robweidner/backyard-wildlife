"use strict";

// Each launch has a fresh origin. Store only the three switches on this Pi.
// A manual replay grant always stays in this page.
function createSoundMemory(headers, current, apply, render) {
  const row = document.createElement("div"),
    title = document.createElement("div"),
    note = document.createElement("small"),
    button = document.createElement("button");
  row.className = "soundRow";
  button.id = "remember";
  button.setAttribute("aria-label", "Remember on this Pi");
  note.setAttribute("role", "status");
  title.append("Remember on this Pi", note);
  row.append(title, button);
  document.getElementById("chimeOption").after(row);

  let remembered = false,
    revision = 0,
    writes = Promise.resolve(),
    uncertain = true,
    failed = false,
    active = false;
  const options = {
    mode: "same-origin",
    credentials: "omit",
    cache: "no-store",
    redirect: "error",
    headers,
  };
  function loading(on) {
    for (const id of ["remember", "auto", "music", "chime"])
      document.getElementById(id).disabled = on;
  }
  function show(message) {
    button.textContent = remembered ? "On" : "Off";
    button.setAttribute("aria-pressed", String(remembered));
    note.textContent =
      message ||
      (remembered
        ? "Saved here. Sound settings return after a restart."
        : "Save these choices, including permission to play new calls.");
  }
  async function read() {
    const response = await fetch("sound-settings", {
      ...options,
      signal: AbortSignal.timeout(4000),
    });
    if (!response.ok) throw Error();
    const saved = await response.json();
    if (
      saved !== null &&
      !["auto", "music", "cue"].every(
        (key) => typeof saved?.[key] === "boolean",
      )
    )
      throw Error();
    return saved;
  }
  // Only fresh station data can resume sound. Late reads never override a tap.
  async function restore() {
    if (active) return;
    active = true;
    const ticket = ++revision;
    await writes;
    if (ticket !== revision || failed) return;
    loading(true);
    uncertain = true;
    try {
      const saved = await read().catch(() => {
        if (ticket === revision) return read();
      });
      if (ticket !== revision || document.hidden) return;
      remembered = saved !== null;
      uncertain = false;
      if (remembered) apply(saved);
      show();
    } catch {
      if (ticket === revision)
        show("Couldn’t read settings. Mute all clears saved sound.");
    } finally {
      if (ticket === revision) loading(false);
    }
  }
  function save(muting = false, forget = false) {
    // Mute is available even before the first reading. If we don't know the
    // saved choices yet, clear them so startup cannot restore an old grant.
    if (!remembered && !forget && !(muting && uncertain)) return;
    revision++;
    loading(false);
    const value = JSON.stringify(remembered ? current() : null);
    show("Saving…");
    // Writes stay ordered across a visibility change or station disconnect.
    const request = writes.then(async () => {
      try {
        const response = await fetch("sound-settings", {
          ...options,
          method: "POST",
          headers: { ...headers, "X-Birds-Sound": value },
          keepalive: true,
          signal: AbortSignal.timeout(5000),
        });
        if (response.status !== 204) throw Error();
        if (writes !== request) return;
        uncertain = failed = false;
        show();
      } catch {
        if (writes !== request) return;
        // Stay quiet rather than reading an older grant on reconnect.
        uncertain = failed = true;
        show("Save failed. Previous settings may return after restart.");
      }
      render();
    });
    writes = request;
  }
  button.onclick = () => {
    remembered = !remembered;
    render();
    save(false, !remembered);
  };
  loading(true);
  show("Waiting for the station…");
  return {
    restore,
    save,
    get failed() {
      return failed;
    },
    get enabled() {
      return remembered;
    },
    suspend() {
      active = false;
      revision++;
      loading(false);
    },
  };
}
