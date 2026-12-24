// The page a station serves on its own network. Plain HTTP, no other sites.
import { ask, el, field, Refused, watch, ago } from "./view.js";
import { hex, hmac } from "./sha256.js";
import { cardPicture, CLAIMED, nextCard, SCREEN, setUp } from "./setup.js";
import { touchKeys } from "./keys.js";

const CONSENT = "2026-12-draft-1"; // the version of the clip text below
const FORGET_CARD_AFTER = 5 * 60000;
const FORGET_IN_SETUP = 60 * 60000; // the download alone can take a while
const PROBLEMS = {
  bad_proof: "That card code did not match. Check the card and try again.",
  not_paired: "This device is no longer connected to the box.",
  not_allowed: "The box did not allow that.",
  slow_down: "Too many tries. Wait a few minutes, then try again.",
  not_found: "That was not found. It may have ended already.",
  setting_up: "The box is being set up.",
  coordinates: "Those numbers do not fit. Latitude goes from 0 to 90 and longitude from 0 to 180.",
  update_needed: "The box needs an update first.",
};
const problem = (error) =>
  PROBLEMS[error.code] ?? (error instanceof Refused ? "The box could not do that just now." : "The box did not answer. Check that this device is on the same network.");

const root = document.querySelector("#view");
const menu = document.querySelector("#menu");
const paused = document.querySelector("#paused");
let view = null;
let redraw = null; // refreshes the settings while a link is under way
let card = ""; // kept in this variable only, and only for a short time
let cardTimer = null;
let setup = null; // the setup steps, while they last
let own = false; // this is the box's own screen
let extra = false; // its Settings window, which opens only after setup

function hold(code) {
  clearTimeout(cardTimer);
  card = code;
  if (code) cardTimer = setTimeout(() => (card = ""), setup ? FORGET_IN_SETUP : FORGET_CARD_AFTER);
}

/** Turns what someone typed into the code on the card. */
export const tidy = (typed) =>
  typed
    .replace(/[-\s]/g, "")
    .toUpperCase()
    .replace(/[IL]/g, "1")
    .replace(/O/g, "0");

/** Reads a scanned code out of the address, and clears the address at once. */
function scanned() {
  const raw = location.hash.slice(1);
  if (raw) history.replaceState(null, "", location.pathname);
  if (raw === "window") {
    // Opened from the box's own screen, which has no other way back.
    const close = document.querySelector("#close");
    close.hidden = false;
    extra = true;
    close.onclick = () => window.close();
    touchKeys();
    return {};
  }
  // The box's own screen gets its code from the box itself.
  const local = raw.startsWith("screen-");
  const code = tidy(local ? raw.slice(7) : raw);
  if (/^\d{8}$/.test(code)) return { join: code };
  if (/^[0-9A-HJKMNP-TV-Z]{16}$/.test(code)) return { card: code, local };
  return {};
}

async function call(method, path, body) {
  const response = await fetch(path, {
    method,
    cache: "no-store",
    redirect: "error",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw await Refused.from(response);
  return response;
}
const json = async (...request) => (await call(...request)).json();

/** Proves that the card is here without sending its code. */
async function prove(action, arg = "") {
  if (!card) throw new Refused(0, "bad_proof", 0);
  const { nonce } = await json("POST", "/v1/challenge");
  const proof = hex(hmac(card, ["yc-home-1", action, nonce, arg].join("\n")));
  try {
    const response = await call("POST", "/v1/owner", { v: 1, action, arg, nonce, proof });
    if (setup) hold(card); // each step gives the next one its full time
    return response.status === 204 ? { nonce } : await response.json().catch(() => ({}));
  } catch (error) {
    error.nonce = nonce;
    if (error.code === "bad_proof") hold("");
    throw error;
  }
}

function screen(...parts) {
  view?.stop();
  view = null;
  clearTimeout(redraw);
  menu.hidden = paused.hidden = true;
  root.replaceChildren(el("main", { class: "card" }, ...parts));
  root.querySelector("h1")?.setAttribute("tabindex", "-1");
  root.querySelector("h1")?.focus();
}

/** A form that shows its own errors and cannot be sent twice at once. */
function form(submit, label, ...fields) {
  const error = el("p", { class: "error", role: "alert" });
  const button = el("button", { class: "main", type: "submit" }, label);
  const made = el("form", {}, ...fields, error, button);
  made.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    button.disabled = true;
    try {
      await submit(Object.fromEntries(new FormData(made)));
    } catch (reason) {
      error.textContent = problem(reason);
    } finally {
      button.disabled = false;
    }
  });
  return made;
}
const cardField = () =>
  field("Card code", {
    name: "card",
    class: "code",
    autocomplete: "off",
    autocapitalize: "characters",
    spellcheck: "false",
    maxlength: "24",
    placeholder: "XXXX-XXXX-XXXX-XXXX",
  });
/** Something sensible to start from, so most people need not type. */
const kind = () => (/iPad|Tablet|Android(?!.*Mobile)/.test(navigator.userAgent) ? "Tablet" : /Mobile/.test(navigator.userAgent) ? "Phone" : "Computer");
const nameField = (value = "") =>
  field("A name for this device", {
    name: "label",
    value,
    maxlength: "40",
    placeholder: "Kitchen tablet",
    autocomplete: "off",
  });

function claim(first, message = "") {
  const pair = async ({ card: typed, label }) => {
    if (typed !== undefined) hold(tidy(typed));
    try {
      await prove("pair-owner", label.trim());
    } catch (error) {
      // A scanned code that failed leaves nothing to type into, so ask again.
      if (typed === undefined && !card) return claim(first, problem(error));
      throw error;
    }
    arrive();
  };
  screen(
    el("h1", {}, first && !extra ? "Set up your box" : "Connect with the card"),
    el("p", {}, card ? "The card was scanned. Name this device to finish." : "Type the code from the card that came with the box, or scan the card with this device's camera."),
    el("p", { class: "error", role: "alert" }, message),
    form(pair, "Connect", card ? null : cardField(), nameField(kind())),
    el("p", {}, "The code stays on this device. Keep the card away from the box."),
    first ? null : el("button", { type: "button", onclick: () => (hold(""), join()) }, "Use an eight-digit code instead"),
  );
}

function join(code = "") {
  const pair = async ({ code: typed = code, label }) => {
    await call("POST", "/v1/pair", { v: 1, code: typed.replace(/\D/g, ""), label: label.trim() });
    watchBirds();
  };
  screen(
    el("h1", {}, "Connect this device"),
    el("p", {}, code ? "Name this device to finish." : "On a device that is already connected, open Settings and choose Add a screen. Then type the code it shows."),
    form(
      pair,
      "Connect",
      code ? null : field("Eight-digit code", { name: "code", class: "code", inputmode: "numeric", pattern: "\\s*(\\d[\\s\\-]*){8}", maxlength: "12", autocomplete: "off" }),
      nameField(),
    ),
    el("button", { type: "button", onclick: () => claim(false) }, "I have the card"),
  );
}

/** Setup if it is not finished yet, and otherwise the birds. */
async function arrive() {
  try {
    await json("GET", "/v1/setup");
  } catch (error) {
    if (error.status === 403) return waitForSetup();
    return watchBirds();
  }
  setup?.stop();
  setup = setUp({ json, change, screen, problem, qr, card: () => card, lost, birds: watchBirds }, own);
  if (card) hold(card);
}
function waitForSetup() {
  screen(
    el("h1", {}, "The box is being set up"),
    el("p", {}, "The birds come back when that is finished."),
    el("button", { class: "main", type: "button", onclick: () => begin() }, "Look again"),
  );
}
function lost(error) {
  menu.hidden = true;
  setup?.stop();
  setup = null;
  if (error?.code === "setting_up") return arrive();
  begin({ lost: error?.status === 401 });
}

async function begin(scan = {}) {
  setup?.stop();
  setup = null;
  if (scan.card) hold(scan.card);
  try {
    if (scan.local) {
      own = true;
      touchKeys();
      await prove("pair-owner", SCREEN);
      return arrive();
    }
    const { pairing } = await json("GET", "/v1/status");
    if (pairing === "setup") return claim(true);
    // A phone that comes back to setup needs its card, but no new name.
    if (scan.card && (await json("GET", "/v1/setup").catch(() => null))) return arrive();
    if (scan.card) return claim(false);
    if (scan.join || scan.lost) return join(scan.join);
    watchBirds();
  } catch {
    screen(
      el("h1", {}, "The box did not answer"),
      el("p", {}, "Check that it has power and that this device is on the same network."),
      el("button", { class: "main", type: "button", onclick: () => begin(scan) }, "Try again"),
    );
  }
}

function watchBirds() {
  setup?.stop();
  setup = null;
  hold("");
  clearTimeout(redraw);
  view?.stop();
  const mine = (view = watch(root, {
    every: 5000,
    feed: async () => {
      const feed = await json("GET", "/v1/feed");
      // A late answer must not say this over another page.
      if (view && view === mine) {
        const yes = feed.station?.state === "paused";
        sayPaused(yes);
        paused.hidden = !yes;
      }
      return feed;
    },
    clip: async (id) => (await call("GET", "/v1/clips/" + id)).arrayBuffer(),
    lost,
  }));
  menu.replaceChildren(el("button", { type: "button", onclick: settings }, "Settings"));
  menu.hidden = false;
}

/** Above the birds. Who paused it is asked once for each pause. */
async function sayPaused(yes) {
  if (yes && paused.hidden) {
    paused.textContent = PAUSED;
    const shown = view;
    const { paused_by: by } = await json("GET", "/v1/listening").catch(() => ({}));
    if (view === shown && !paused.hidden) paused.textContent = pausedWords(by);
  }
}

/** Asks for the card if needed, then does one action. */
async function change(action, arg) {
  if (!card) {
    const answer = await ask({
      title: "Card code needed",
      body: [setup ? "Scan the card again, or type its code. Setup then goes on at this step." : "This needs the code from the box's card. This page forgets it after five minutes."],
      fields: [cardField()],
      yes: "Continue",
    });
    if (!answer) return null;
    hold(tidy(answer.card));
  }
  return prove(action, arg);
}

async function settings() {
  const name = view?.name() ?? "the box";
  try {
    showSettings(await choices(), name);
  } catch (error) {
    if (error.status === 401) return begin({ lost: true });
    if (error.code === "setting_up") return arrive();
    ask({ title: "Settings", body: [problem(error)], no: null });
  }
}

/** Everything an owner may see, or for other devices only whether the box listens. */
async function choices() {
  const not = (error) => {
    if (error.status !== 403) throw error;
    return null;
  };
  const now = await json("GET", "/v1/settings").catch(not);
  return now ?? { watcher: true, box: await json("GET", "/v1/listening").catch(not) };
}

function showSettings(now, name, message = "") {
  const error = el("p", { class: "error", role: "alert" }, message);
  const again = async (note = "") => {
    // Someone may have gone back to the birds while the box was answering.
    const fresh = await choices();
    if (error.isConnected) showSettings(fresh, name, note);
  };
  const act = (label, work, kind = "") => {
    const button = el("button", { type: "button", class: kind }, label);
    button.addEventListener("click", async () => {
      error.textContent = "";
      button.disabled = true;
      try {
        await work();
      } catch (reason) {
        if (reason.status === 401 && reason.code === "not_paired") return begin({ lost: true });
        error.textContent = problem(reason);
        error.scrollIntoView({ block: "nearest" });
      } finally {
        button.disabled = false;
      }
    });
    return button;
  };
  const back = el("button", { class: "main", type: "button", onclick: watchBirds }, "Back to the birds");
  const leave = act("Disconnect this device", async () => {
    if (!(await ask({ title: "Disconnect this device?", body: ["It needs a new code to connect again."], yes: "Disconnect" }))) return;
    await call("DELETE", "/v1/pass");
    begin({ lost: true });
  });
  const pause = act("Pause listening", async () => {
    const sure = await ask({
      title: "Pause listening?",
      body: ["The microphone goes off now. To start it again, someone needs the code from the box's card."],
      yes: "Pause",
    });
    if (!sure) return;
    await call("POST", "/v1/pause");
    await again();
  });
  if (now.watcher) {
    const { box } = now;
    screen(
      el("h1", {}, "Settings"),
      el("p", {}, `This device can watch and play sounds${box ? ", and it can pause listening" : ""}. Connect it with the card to change anything else.`),
      box?.unsaved ? el("p", { class: "why" }, UNSAVED) : null,
      box ? el("p", { class: box.listening ? "" : "why" }, box.listening ? "Listening is on." : pausedWords(box.paused_by)) : null,
      box?.listening ? el("div", { class: "row" }, pause) : null,
      error,
      el("div", { class: "row" }, back, el("button", { type: "button", onclick: () => claim(false) }, "I have the card"), leave),
    );
    return;
  }

  const set = (action, arg) => async () => {
    if (await change(action, arg)) await again();
  };
  const add = async () => {
    const reply = await change("add-viewer");
    if (!reply) return;
    const code = String(reply.code);
    const address = location.origin + "/#" + code;
    await ask({
      title: "Add a screen",
      body: [
        "Scan this with the new device's camera. The code works once, for ten minutes.",
        qr(address),
        "Or open this address on the new device and type the code:",
        el("p", {}, el("strong", {}, location.origin)),
        el("p", { class: "big" }, code.slice(0, 4) + " " + code.slice(4)),
      ],
      yes: "Done",
      no: null,
    });
    await again();
  };
  const devices = (now.devices ?? []).map((device) =>
    el(
      "li",
      {},
      el("span", {}, `${device.label} (${device.role === "owner" ? "owner" : "can watch"})`),
      act("Remove", async () => {
        if (!(await ask({ title: "Remove " + device.label + "?", body: ["It stops showing birds at its next update."], yes: "Remove" }))) return;
        if (await change("remove-device", String(device.device))) await again();
      }),
    ),
  );
  const removeAll = act("Remove every device", async () => {
    if (!(await ask({ title: "Remove every device?", body: ["This one is removed too. You need the card to connect again."], yes: "Remove all" }))) return;
    if (await change("remove-all")) begin({ lost: true });
  }, "risk");

  const homeOn = act("Turn on sound at home", async () => {
    const agreed = await ask({
      title: "Play bird sounds at home?",
      body: [
        "Connected devices can play the three-second sound of a matched bird.",
        "Sounds can contain the voices of people nearby.",
        "Traffic on your home network is not encrypted by the box. Someone already on your Wi-Fi could listen in or copy a device's access.",
      ],
      yes: "Turn on",
    });
    if (agreed && (await change("home-clips", "on"))) await again();
  });

  screen(
    el("h1", {}, "Settings"),
    error,
    back,
    el(
      "section",
      {},
      el("h2", {}, "Screens"),
      el("ul", { class: "plain" }, ...devices),
      el("div", { class: "row" }, act("Add a screen", add), leave, removeAll),
    ),
    el(
      "section",
      {},
      el("h2", {}, "Sound at home"),
      el("p", {}, now.home_clips ? "On. Connected devices can play bird sounds." : "Off. Screens show birds without sound."),
      now.home_clips ? act("Turn off sound at home", set("home-clips", "off")) : homeOn,
      el("p", {}, now.near_screen ? "Matching pauses while a home screen plays a sound." : "If the microphone can hear a screen, pause matching while a sound plays."),
      act(now.near_screen ? "Stop pausing" : "Pause while playing", set("near-screen", now.near_screen ? "off" : "on")),
    ),
    sharing(now.sharing ?? { state: "off" }, { act, set, again, name }),
    now.box ? boxSection(now.box, { act, set, again, pause }) : null,
    cardSection(now.box, { act }),
  );
  if (["linking", "confirm"].includes(now.sharing?.state))
    redraw = setTimeout(poll, 5000);
  async function poll() {
    try {
      const fresh = await json("GET", "/v1/settings");
      if (!error.isConnected) return;
      if (fresh.sharing?.state !== now.sharing.state && !document.querySelector("dialog"))
        return showSettings(fresh, name);
    } catch {
      // The next try may work.
    }
    if (error.isConnected) redraw = setTimeout(poll, 5000);
  }
}

const TROUBLE = {
  microphone: "The microphone is not connected. Plug it back in, and listening starts again.",
  listening: "Listening keeps stopping. Unplug the box, wait ten seconds, and plug it in again. If that does not help, choose Change setup.",
};
const PAUSED = "Listening is paused. The microphone is off. To start it again you need the code from the box's card.";
const pausedWords = (by) => (by ? `${PAUSED} Paused by: ${by}.` : PAUSED);
const UNSAVED = "This works now, but the box could not save it. It keeps trying. If the box restarts before then, it goes back to how it was.";
/** Things only a box that runs by itself can do. */
function boxSection(box, { act, set, again, pause }) {
  const phonesOff = act("Turn off watching on phones", async () => {
    const agreed = await ask({
      title: "Turn off watching on phones?",
      body: [
        "Phones and tablets, this one too, can no longer reach the box.",
        box.screen ? "To turn it on again, use Settings on the box's own screen." : "This box has no screen. To reach it again you would have to attach one. To stop listening for a while, pause it instead.",
      ],
      yes: "Turn off",
    });
    const done = agreed && (await change("home-viewing", "off"));
    if (done) screen(el("h1", {}, "Watching on phones is off"), el("p", {}, "The box keeps listening."), done.unsaved ? el("p", { class: "why" }, UNSAVED) : null);
  });
  const phonesOn = act("Turn on watching on phones", async () => {
    const agreed = await ask({
      title: "Watch on phones and tablets?",
      body: ["Devices that you connect can see the birds on your home Wi-Fi.", "The box does not encrypt this. Someone already on your Wi-Fi with the right tools could read the list of birds."],
      yes: "Turn on",
    });
    if (agreed && (await change("home-viewing", "on"))) await again("Phones can connect in a few seconds. Scan the card with the phone.");
  });
  const redo = act("Change setup", async () => {
    const agreed = await ask({ title: "Change setup?", body: ["Listening stops until you finish. Your answers are kept, and you can change the place, time zone, microphone and name."], yes: "Change setup" });
    if (!agreed || !(await change("setup-again"))) return;
    const wait = async (tries) => {
      if (await json("GET", "/v1/setup").catch(() => null)) return arrive();
      if (tries) return new Promise((next) => setTimeout(next, 500)).then(() => wait(tries - 1));
      return begin();
    };
    await wait(20);
  });
  return el(
    "section",
    { id: "box" },
    el("h2", {}, "The box"),
    box.claimed ? el("p", { class: "why", role: "alert" }, CLAIMED) : null,
    box.unsaved ? el("p", { class: "why" }, UNSAVED) : null,
    box.problem ? el("p", { class: "why" }, TROUBLE[box.problem] ?? TROUBLE.listening) : null,
    el("p", { class: box.listening ? "" : "why" }, box.listening ? "Listening is on." : pausedWords(box.paused_by)),
    box.listening ? pause : act("Turn listening on again", set("listening", "on")),
    el("div", { class: "row" }, redo, own || location.hostname === "127.0.0.1" ? phonesOn : null, phonesOff),
  );
}

/** Both sides work out the new code from the old one, so it never travels. */
async function newCard(action, box) {
  const title = action === "erase" ? "The box is erased" : "Your new card";
  if (!card) {
    const answer = await ask({ title: "Card code needed", body: ["This needs the code from the box's card."], fields: [cardField()], yes: "Continue" });
    if (!answer) return;
    hold(tidy(answer.card));
  }
  const old = card;
  let nonce;
  let sure = true;
  try {
    ({ nonce } = await prove(action));
  } catch (error) {
    // A plain no came before any change. After anything else, a new code may count.
    if (!error.nonce || (error instanceof Refused && error.status < 500)) throw error;
    ({ nonce } = error);
    sure = false;
  }
  hold("");
  screen(
    el("h1", {}, sure ? title : "Keep both cards for now"),
    !sure ? null : el("p", {}, action === "erase" ? "Its birds, settings and connected devices are gone, and the old card no longer works. Whoever sets it up next needs this new card." : "The old card no longer works. Devices that are connected stay connected."),
    sure ? null : el("p", { class: "why" }, "The box did not say that it finished. Save this new code and keep the old card. Try the new code first. If it is refused, the old card still works." + (action === "erase" ? " Before you give the box away, check that it asks to be set up." : "")),
    cardPicture(nextCard(old, nonce), box?.address ?? location.origin + "/", qr),
    el("p", {}, "Print this page or take a photo before you leave it. It is not shown again."),
    el("div", { class: "row" }, el("button", { class: "main", type: "button", onclick: () => window.print() }, "Print"), el("button", { type: "button", onclick: () => begin() }, "I have saved it")),
  );
}
function cardSection(box, { act }) {
  const renew = act("Make a new card code", async () => {
    if (await ask({ title: "Make a new card code?", body: ["Do this if someone else may have seen the card. The old card stops working at once. Have paper or a camera ready."], yes: "Make a new code" })) await newCard("new-card", box);
  });
  const erase = act("Erase this box", async () => {
    const agreed = await ask({
      title: "Erase this box?",
      body: ["This deletes its birds, settings, place and connected devices, and it stops listening. Do it before you give the box away.", "If you shared birds outside your home, first choose Stop and delete everything shared.", "The card gets a new code. Have paper or a camera ready."],
      yes: "Erase everything",
    });
    if (agreed) await newCard("erase", box);
  }, "risk");
  return el("section", { id: "card" }, el("h2", {}, "The card"), el("p", {}, "Every change needs the card, except pausing. Keep it private and away from the box."), el("div", { class: "row" }, renew, box ? erase : null));
}

const REASONS = {
  sharing_ended: "The sharing service ended sharing for this box.",
  bad_key: "The sharing service no longer accepts this box.",
  not_found: "The sharing service no longer has this box.",
  not_allowed: "The sharing service refused this box.",
  unconfirmed: "The sharing service did not get this box's confirmation.",
  update_needed: "The box needs an update before it can share. Bird names are then shared again by themselves, unless you turn sharing off. Sound clips stay off.",
  no_answer: "The sharing service did not answer for 14 days, so the box stopped trying.",
  not_erased: "The sharing service did not confirm the deletion for 14 days, so the box stopped asking. What was shared may still be online. Sign in to the sharing site to delete it.",
  asked_again: "Sharing and sound clips were turned off, because the box asked everyone at home for their agreement again. You can turn them on again here. What was shared before is still online until you delete it.",
  not_saved: "The box could not read or save its sharing settings, so it started with sharing and sound clips off. What was shared before may still be online. You can delete it on the sharing site.",
  denied: "The code was refused on the sharing site.",
  expired: "The code ran out before anyone approved it.",
  consent_needed: "The sharing service needs you to agree to sound clips again.",
};
function sharing(share, { act, set, again, name }) {
  // While a deletion is wanted, an update means something else than below.
  const unread = share.problem === "not_saved";
  const why = share.problem && (!share.erasing || unread) ? (Object.hasOwn(REASONS, share.problem) ? REASONS[share.problem] : `The sharing service refused something (${share.problem}).`) : null;
  const part = (...parts) =>
    el(
      "section",
      { id: "sharing" },
      el("h2", {}, "Sharing outside your home"),
      share.notice ? el("p", { class: "notice" }, "Message from the sharing service: " + share.notice) : null,
      why ? el("p", { class: "why" }, why) : null,
      share.unsaved ? el("p", { class: "why" }, "Your last change works now, but the box could not save it yet. It keeps trying. If the box restarts before then, look here again.") : null,
      ...parts,
    );
  const start = act("Turn on sharing", async () => {
    const agreed = await ask({
      title: "Share this box's birds?",
      body: [
        "The box sends bird names, the times they were heard, and whether it is listening to the sharing service on the internet. Only you and people you invite can see them.",
        "The person who runs the service can also see them. Bird names are kept there for 30 days.",
        `The box is shared under the name “${name}”. If that contains an address or a surname, change it on the box first.`,
        "No sound is shared unless you turn it on separately. You can stop at any time.",
      ],
      yes: "Turn on sharing",
    });
    if (!agreed) return;
    if (await change("share", "on")) await again();
  });
  const off = act("Turn off sharing", async () => {
    if (await change("share", "off")) await again();
  });
  const erase = act("Stop and delete everything shared", async () => {
    if (!(await ask({ title: "Delete everything shared?", body: ["The service deletes this box's birds, sounds, viewers and invitations. Birds stay visible at home."], yes: "Delete" }))) return;
    if (await change("share-erase")) await again();
  }, "risk");

  switch (share.state) {
    case "linking": {
      const site = /^https?:\/\//.test(share.verify_url) ? share.verify_url : null;
      return part(
        ...(share.user_code
          ? [
              el("p", {}, "Open the sharing site, sign in, and type this code:"),
              el("p", { class: "big" }, share.user_code),
              site && el("p", {}, el("a", { href: site, target: "_blank", rel: "noopener noreferrer" }, site)),
            ]
          : [el("p", {}, "Waiting for the code to be approved.")]),
        off,
      );
    }
    case "confirm":
      return part(
        el("p", {}, "This account wants to receive your birds:"),
        el("p", {}, el("strong", {}, share.account_hint ?? "Unknown account")),
        el("p", {}, "Nothing is sent until you confirm. If it is not yours, refuse it."),
        el(
          "div",
          { class: "row" },
          share.station_id && share.account_hint ? act("This is my account", set("share-confirm", share.station_id), "main") : null,
          act("Refuse", set("share", "off")),
        ),
      );
    case "on":
    case "retrying": {
      const on = share.clips === "on";
      return part(
        el("p", {}, share.state === "on" ? "On." : "On, but the service is not answering. The box will keep trying."),
        el("p", {}, "Shared with " + (share.account_hint ?? "your account") + ". Waiting to be sent: " + Number(share.waiting ?? 0) + "."),
        el("h3", {}, "Sound clips"),
        el("p", {}, on ? "On. Short clips of matched birds are shared." : "Off. Only names and times are shared."),
        on
          ? act("Turn off sound clips", async () => {
              if (!(await change("share-clips", "off"))) return;
              await again("No more clips are shared. To delete clips already shared, sign in to the sharing site, or stop and delete everything here.");
            })
          : act("Turn on sound clips", async () => {
              const agreed = await ask({
                title: "Share short sound clips too?",
                body: [
                  "Each clip is the three seconds in which a bird was matched.",
                  "Clips can contain the voices of people in your home, visitors or neighbors. The box looks for speech before it sends a clip, but it can miss voices, and this has not been tested on real ones.",
                  "People you invite can play clips, save them and pass them on. The person who runs the service could hear them too.",
                  "Clips are kept for 7 days. You can delete them sooner on the sharing site.",
                  "A clip waits ten minutes before it is sent, so you can turn this off first.",
                ],
                yes: "Share clips",
              });
              if (agreed && (await change("share-clips", CONSENT))) await again();
            }),
        el("h3", {}, "Stopping"),
        el("p", {}, "Turning off stops sending. What was already shared stays online until its time is up or you delete it. The box keeps its key only so that you can delete everything later. Turning sharing on again needs a new code."),
        el("div", { class: "row" }, off, erase),
      );
    }
    case "ended":
      return part(
        el("p", {}, "Sharing has ended. The box keeps working at home."),
        // Without its key, the box can no longer ask for a deletion.
        share.account_hint ? null : el("p", {}, "To delete what was shared, sign in to the sharing site."),
        el("div", { class: "row" }, start, off, share.account_hint ? erase : null),
      );
    default:
      if (share.erasing && unread)
        return part(
          el("p", {}, "Off. No birds or sounds are sent. Deleting everything that was shared still has to be done or confirmed. The box keeps trying."),
        );
      if (share.erasing)
        return part(
          el("p", {}, "Off. The box has asked the sharing service to delete everything, and the service has not confirmed it yet. The box keeps asking. You can turn sharing on again after that."),
          share.problem === "update_needed" ? el("p", { class: "why" }, "The service will not confirm it until the box has an update. The box asks again after that.") : null,
        );
      if (share.account_hint)
        return part(
          el("p", {}, `Off. No birds or sounds are sent. What was shared with ${share.account_hint} stays online until its time is up or you delete it.`),
          el("p", {}, "The box keeps its key only so that you can delete everything here. Turning sharing on again needs a new code."),
          el("div", { class: "row" }, start, erase),
        );
      return part(el("p", {}, unread ? "Off. No birds or sounds are sent." : "Off. Nothing leaves your home."), start);
  }
}

/**
 * Draws a QR code: version 3, level L, up to 53 bytes, always mask 0.
 * One fixed size is enough for the box's own address and a short code.
 */
export function qr(message) {
  const data = new TextEncoder().encode(message);
  if (data.length > 53) return null;
  const bits = [];
  const put = (value, count) => {
    for (let n = count - 1; n >= 0; n--) bits.push((value >> n) & 1);
  };
  put(4, 4);
  put(data.length, 8);
  data.forEach((b) => put(b, 8));
  put(0, 4);
  const words = [];
  for (let n = 0; n < bits.length; n += 8)
    words.push(bits.slice(n, n + 8).reduce((sum, bit) => sum * 2 + bit, 0));
  for (let pad = 0xec; words.length < 55; pad ^= 0xec ^ 0x11) words.push(pad);

  // Fifteen error correction bytes in the field GF(256).
  const times = (a, b) => {
    let out = 0;
    for (; b; b >>= 1, a = (a << 1) ^ (a & 128 ? 0x11d : 0)) if (b & 1) out ^= a;
    return out;
  };
  let divisor = [1];
  for (let n = 0, root = 1; n < 15; n++, root = times(root, 2))
    divisor = [...divisor, 0].map((x, i) => x ^ (i ? times(divisor[i - 1], root) : 0));
  const rest = [...words, ...Array(15).fill(0)];
  for (let n = 0; n < 55; n++) {
    const lead = rest[n];
    divisor.forEach((x, i) => (rest[n + i] ^= times(x, lead)));
  }
  words.push(...rest.slice(55));

  const size = 29;
  const grid = Array.from({ length: size }, () => Array(size).fill(null));
  const square = (top, left, wide, dark) => {
    for (let y = 0; y < wide; y++)
      for (let x = 0; x < wide; x++)
        if (grid[top + y]?.[left + x] !== undefined) grid[top + y][left + x] = dark(y, x);
  };
  const ring = (middle, light) => (y, x) => {
    const away = Math.max(Math.abs(y - middle), Math.abs(x - middle));
    return away !== light && away <= 3 ? 1 : 0;
  };
  for (const [top, left] of [[-1, -1], [-1, 21], [21, -1]]) square(top, left, 9, ring(4, 2));
  square(20, 20, 5, ring(2, 1));
  for (let n = 8; n < 21; n++) grid[6][n] = grid[n][6] = 1 - (n % 2);
  const format = 0b111011111000100;
  for (let n = 0; n < 15; n++) {
    const bit = (format >> n) & 1;
    if (n < 6) grid[n][8] = bit;
    else if (n < 8) grid[n + 1][8] = bit;
    else if (n === 8) grid[8][7] = bit;
    else grid[8][14 - n] = bit;
    if (n < 8) grid[8][size - 1 - n] = bit;
    else grid[size - 15 + n][8] = bit;
  }
  grid[size - 8][8] = 1;
  const stream = words.flatMap((w) => Array.from({ length: 8 }, (_, n) => (w >> (7 - n)) & 1));
  let at = 0;
  for (let right = size - 1, up = true; right > 0; right -= 2, up = !up) {
    if (right === 6) right--;
    for (let step = 0; step < size; step++) {
      const y = up ? size - 1 - step : step;
      for (const x of [right, right - 1])
        if (grid[y][x] === null) grid[y][x] = (stream[at++] ?? 0) ^ ((y + x) % 2 === 0 ? 1 : 0);
    }
  }

  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `-4 -4 ${size + 8} ${size + 8}`);
  svg.setAttribute("class", "qr");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Code to scan with the new device");
  svg.setAttribute("shape-rendering", "crispEdges");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", grid.flatMap((line, y) => line.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : ""))).join(""));
  svg.append(path);
  return svg;
}

window.addEventListener("hashchange", () => {
  const scan = scanned();
  if (scan.card || scan.join) begin(scan);
});
begin(scanned());
