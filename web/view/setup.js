// First setup, step by step, on a phone or on the box's own screen.
// The box saves every answer at once, so this page can be closed at any point.
import { ask, el, field, Refused } from "./view.js";
import { hex, hmac } from "./sha256.js";

export const SCREEN = "The box's own screen"; // its label while setup lasts
export const CLAIMED =
  "Warning: another device on your Wi-Fi also answers to this box's name. It may be trying to get your card code. Do not scan the card or type its code until you have found that device and taken it off the Wi-Fi. If you already used the card, a new code from Settings is not enough, because that device could work it out. Make a fresh card at the box itself, as the setup guide says. Then remove devices you do not know.";
const STEPS = ["consent", "place", "model", "microphone", "finish"];
const LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";

/** The code that follows this one. The box works out the same one, so it is never sent. */
export function nextCard(code, nonce) {
  const digest = hex(hmac(code, "yc-card-1\n" + nonce)).slice(0, 20);
  let bits = BigInt("0x" + digest);
  let out = "";
  for (let n = 0; n < 16; n++, bits >>= 5n) out = LETTERS[Number(bits & 31n)] + out;
  return out;
}
const grouped = (code) => code.match(/.{4}/g).join("-");

/** A card to print, photograph or copy by hand. */
export function cardPicture(code, address, qr) {
  return el(
    "section",
    { class: "print" },
    el("h2", {}, "Yard Chorus card"),
    qr(address + "#" + code),
    el("p", { class: "big" }, grouped(code)),
    el("p", {}, "Scan this with a phone on your home Wi-Fi, or open " + address + " and type the code."),
    el("p", {}, "Keep it private and away from the box. Anyone with this card can change the box."),
  );
}

const MODEL = {
  space: "The memory card is too full for the bird model. It needs about 600 MB of free space.",
  offline: "The download stopped. Check that the box's Wi-Fi has internet.",
  busy: "Another program on the box is already getting the bird model. Wait a few minutes, then try again.",
  damaged: "The downloaded files did not pass their check, so they were not used.",
};
const listOf = (...lines) => el("ul", { class: "points" }, ...lines.map((line) => el("li", {}, line)));
const degrees = (value, plus, minus) => Math.abs(value).toFixed(1) + "° " + (value < 0 ? minus : plus);

/**
 * tools: json, change(action, arg), screen(...parts), problem(error), qr, card(),
 *        lost(error), birds(). own is true on the box's own screen.
 */
export function setUp(tools, own) {
  const { json, screen, problem, qr } = tools;
  let state = null;
  let shown = null; // the step that is drawn now
  let drawn = null; // the same, or the search that belongs to a step
  let chosen = null; // a step someone went back to
  let update = () => {};
  let timer = null;
  let stopped = false;
  let phone = null; // the code that is waiting for a phone
  let here = false; // someone chose to go on at the box's own screen
  let misses = 0;

  const stop = () => {
    stopped = true;
    clearTimeout(timer);
  };
  const error = el("p", { class: "error", role: "alert" });

  /** A button that does one thing, shows what went wrong, and then looks again. */
  function act(label, work, kind = "") {
    const button = el("button", { type: "button", class: kind }, label);
    button.addEventListener("click", async () => {
      error.textContent = "";
      button.disabled = true;
      try {
        await work();
      } catch (reason) {
        if (reason.status === 401 && reason.code === "not_paired") return leave(reason);
        error.textContent = reason.code === "clock" ? "The box does not know the time yet. Check its Wi-Fi, wait a minute, then try again." : problem(reason);
        error.scrollIntoView({ block: "nearest" });
      } finally {
        button.disabled = false;
      }
    });
    return button;
  }
  const leave = (reason) => {
    stop();
    tools.lost(reason);
  };
  /** Saves one answer. Without the card nothing changes. */
  async function answer(action, arg, next = null) {
    if (!(await tools.change(action, arg))) return false;
    chosen = next;
    await look();
    return true;
  }
  const go = (step) => () => {
    chosen = step;
    draw();
  };

  function page(title, ...parts) {
    const step = STEPS.indexOf(shown);
    const back = step > 0 ? el("button", { type: "button", onclick: go(STEPS[step - 1]) }, "Back") : null;
    screen(
      el("p", { class: "steps" }, `Step ${step + 1} of ${STEPS.length}`),
      el("h1", {}, title),
      state.claimed ? el("p", { class: "why", role: "alert" }, CLAIMED) : null,
      state.damaged ? el("p", { class: "why" }, "The box could not read its earlier settings, so it asks for them again.") : null,
      ...parts,
      error,
      el(
        "div",
        { class: "row" },
        back,
        own ? act("Use a phone instead", async () => {
          const lent = await tools.change("setup-phone", "");
          if (!lent) return;
          phone = lent;
          here = false;
          await look();
        }) : null,
      ),
    );
  }

  const draws = {
    consent() {
      const clock = el("p", { class: "why", role: "status" });
      page(
        "Before it listens",
        el(
          "section",
          {},
          el("h2", {}, "What the box hears and keeps"),
          listOf(
            "Its microphone is on all day and all night. It hears everything nearby, including people talking.",
            "It checks three seconds of sound at a time for birds, and then drops the sound. It saves no recordings.",
            "It keeps a list of the birds it matched, with the time of each. It also notes sounds that may be dogs or squirrels.",
            "Nothing it hears leaves your home. The box uses the internet to get the bird model and the correct time.",
          ),
        ),
        el(
          "section",
          {},
          el("h2", {}, "Does everyone at home agree?"),
          el("p", {}, "Ask the people who live here first. Tell visitors and people who work here too. Point the microphone at the yard, away from places where people talk, and away from the neighbors."),
          el("p", {}, "Do not use the box to listen to people."),
          el("p", {}, "The microphone stays off until you test it in a later step. You can stop it at any time: unplug the box, or pause it in Settings on a connected phone at home or on the box's own screen. The box's screen must first be connected with the code from your card. Starting again after a pause needs that code."),
          state.agreed || state.damaged ? el("p", { class: "why" }, "Agreeing here again turns off sharing outside your home, sound on phones, sound clips, weather and bats.") : null,
          clock,
          act("Everyone here agrees", () => answer("setup-consent", state.consent), "main"),
        ),
        el("p", {}, "If someone does not agree, close this page. The microphone stays off."),
      );
      return () => (clock.textContent = state.clock ? "" : "The box is still setting its clock. This takes about a minute once it has internet.");
    },

    place() {
      if (!state.place || chosen === "search") return search();
      const { latitude, longitude, near } = state.place;
      const mine = Intl.DateTimeFormat().resolvedOptions().timeZone;
      let zone = state.zone ?? state.place.zone ?? mine;
      const clock = el("strong", {});
      const time = () =>
        (clock.textContent = new Intl.DateTimeFormat(undefined, { timeZone: zone, weekday: "long", hour: "numeric", minute: "2-digit" }).format(state.now * 1000));
      const zones = [...new Set([zone, mine, ...Intl.supportedValuesOf("timeZone")])];
      const pick = el("select", { name: "zone" }, ...zones.map((one) => el("option", { value: one }, one.replaceAll("_", " "))));
      pick.addEventListener("change", () => {
        zone = pick.value;
        time();
      });
      page(
        "Is this right?",
        el(
          "section",
          {},
          el("h2", {}, near ? "Near " + near : "No town nearby"),
          el("p", {}, `The box keeps only this rounded place: ${degrees(latitude, "north", "south")}, ${degrees(longitude, "east", "west")}. That is within about 5 miles (8 km). It uses the place to know which birds live there.`),
          act("Choose another place", go("search")),
        ),
        el(
          "section",
          {},
          el("h2", {}, "The time there"),
          el("p", {}, "It is ", clock, "."),
          el("label", {}, "Time zone", pick),
        ),
        el("p", { class: "why", role: "status", hidden: state.clock }, "The box is still setting its clock."),
        act("Yes, this is right", () => answer("setup-zone", zone), "main"),
      );
      return time;
    },

    model() {
      page(
        "Get the bird model",
        el("p", {}, "The box recognizes birds with a model made by the BirdNET team. It downloads it once, about 390 MB, and checks every file."),
        el(
          "section",
          {},
          el("h2", {}, "Its terms"),
          listOf(
            "The model is free to use, under the Apache License 2.0.",
            "You may not use it to watch or listen to people in secret, or to harm wildlife.",
            "Its answers can be wrong. The BirdNET team does not run or support this box.",
          ),
          ...[
            ["Full license", "https://github.com/birdnet-team/model-converter/blob/main/MODEL_LICENSE.md"],
            ["Acceptable use policy", "https://github.com/birdnet-team/model-converter/blob/main/ACCEPTABLE_USE.md"],
          ].map(([name, address]) =>
            // The box's own screen shows one page only, so it gets no way out of it.
            own ? el("p", {}, name + ": " + address) : el("p", {}, el("a", { href: address, target: "_blank", rel: "noopener noreferrer" }, name)),
          ),
        ),
        act(state.step === "model" ? "Agree and download" : "Continue", () => answer("setup-model", state.terms), "main"),
      );
      return () => {};
    },

    microphone() {
      const spot = el("div", { class: "stack" });
      const meter = el("meter", { min: "0", max: "100", "aria-label": "How loud it is" });
      const said = el("p", { role: "status" });
      const test = act("Test microphone", async () => {
        if (await tools.change("setup-test", device())) await look();
      }, "main");
      const use = act("Use this microphone", () => answer("setup-microphone", device()));
      const resume = act("Turn listening on again", async () => {
        if (await tools.change("listening", "on")) await look();
      });
      let key = null;
      let testing = false; // a result counts only for the microphone chosen now
      const device = () => spot.querySelector("input:checked")?.value ?? state.microphones[0]?.device;
      page(
        "Test the microphone",
        spot,
        el("p", {}, "The test shows how loud it is for a few seconds. It keeps no sound and stops by itself."),
        resume,
        meter,
        said,
        el("div", { class: "row" }, test, use),
      );
      return () => {
        const now = JSON.stringify(state.microphones);
        if (key !== now) {
          key = now;
          testing = false;
          const list = state.microphones;
          const before = state.microphone;
          spot.replaceChildren(
            ...(list.length === 0
              ? [el("p", { class: "why", role: "status" }, "No microphone found. Plug a USB microphone into the box. This page notices it by itself.")]
              : list.length === 1
                ? [el("p", {}, "Found: ", el("strong", {}, list[0].label))]
                : [
                    el(
                      "fieldset",
                      {},
                      el("legend", {}, "Which one listens to the yard?"),
                      ...list.map((one, n) =>
                        el("label", { class: "pick" }, el("input", { type: "radio", name: "microphone", value: one.device, checked: before ? one.device === before : n === 0, onchange: () => ((testing = false), update()) }), one.label),
                      ),
                    ),
                  ]),
          );
        }
        const { state: phase, level, heard, left_s: left } = state.test;
        const running = phase === "running";
        testing ||= running;
        const ended = testing && phase === "done";
        meter.hidden = !running;
        meter.value = level;
        resume.hidden = !state.paused;
        test.hidden = state.paused || !state.microphones.length;
        test.disabled = running;
        test.textContent = ended || (testing && phase === "failed") ? "Test again" : "Test microphone";
        test.className = ended && heard ? "" : "main";
        use.hidden = !ended;
        use.className = heard ? "main" : "";
        use.textContent = heard ? "Use this microphone" : "Use it anyway";
        const words = state.paused
          ? "Listening is paused, so the microphone stays off."
          : running
            ? `Clap or talk near the microphone. ${heard ? "It hears you." : "Listening…"} (${left})`
            : ended
              ? heard
                ? "The microphone works. The test is over."
                : "It heard almost nothing. Check the plug, then test again and clap close to it."
              : testing && phase === "failed"
                ? "The microphone could not be opened. Unplug it, plug it in again, and test once more."
                : "";
        if (said.textContent !== words) said.textContent = words;
      };
    },

    finish() {
      const name = field("Name on the screen", { name: "name", maxlength: "40", autocomplete: "off", value: state.name });
      const row = (label, value, step) => el("li", {}, el("span", {}, label + ": " + value), el("button", { type: "button", "aria-label": "Change " + label.toLowerCase(), onclick: go(step) }, "Change"));
      const place = state.place;
      const microphone = state.microphones.find((one) => one.device === state.microphone);
      const wait = el("p", { role: "status" });
      const finish = async (home) => {
        const typed = name.querySelector("input").value.trim();
        if (typed && typed !== state.name && !(await tools.change("setup-name", typed))) return;
        if (!(await tools.change("setup-finish", home ? "home" : "no-home"))) return;
        end(home);
      };
      const yes = act("Finish and watch on phones", () => finish(true), "main");
      const no = act("Finish without phones", async () => {
        const sure = state.screen || own || (await ask({
          title: "Finish without phones?",
          body: ["This box has no screen, so nobody could see its birds. This device could not reach the box again to change that. You would have to attach a screen."],
          yes: "Finish without phones",
        }));
        if (sure) await finish(false);
      });
      page(
        "Almost done",
        el(
          "section",
          {},
          el("ul", { class: "plain" },
            row("Place", place.near ? "near " + place.near : degrees(place.latitude, "north", "south") + ", " + degrees(place.longitude, "east", "west"), "place"),
            row("Time zone", state.zone.replaceAll("_", " "), "place"),
            row("Microphone", microphone?.label ?? "not plugged in now", "microphone")),
          name,
        ),
        el(
          "section",
          {},
          el("h2", {}, "Watch on phones and tablets?"),
          el("p", {}, "Phones and tablets that you connect can see the birds while they are on your home Wi-Fi. Without this, only a screen on the box shows them. You can turn it off later in Settings."),
          el("p", {}, "The box does not encrypt this. Someone already on your Wi-Fi with the right tools could read the list of birds."),
          el("p", {}, "Bird sounds on phones and sharing outside your home are separate choices. You find both later in Settings."),
        ),
        state.borrowed ? el("p", { class: "why" }, "First, go to the box's screen and tap “Show the card code”. Take a photo of it. You need it later to change anything.") : null,
        own ? cardButton() : null,
        wait,
        el("div", { class: "row" }, yes, no),
      );
      return () => {
        const ready = state.model.state === "ready";
        wait.textContent = ready ? "" : "The bird model is still on its way. You can finish as soon as it is here.";
        yes.disabled = no.disabled = !ready;
      };
    },
  };

  function search() {
    const results = el("div", { class: "stack", role: "status" });
    const choose = (latitude, longitude) => answer("setup-place", latitude.toFixed(1) + "," + longitude.toFixed(1), "place");
    const wanted = (...fields) => {
      const made = el("form", {}, ...fields);
      made.addEventListener("submit", (event) => {
        event.preventDefault();
        made.querySelector("button").click();
      });
      return made;
    };
    const town = field("Town or US ZIP code", { name: "town", maxlength: "60", autocomplete: "off", placeholder: "Springfield, IL" });
    const find = act("Find", async () => {
      const text = town.querySelector("input").value.trim();
      if (!text) return;
      const { places } = await json("GET", "/v1/places?q=" + encodeURIComponent(text));
      results.replaceChildren(
        ...(places.length
          ? places.map((one) => act(one.label, () => choose(one.latitude, one.longitude)))
          : [el("p", {}, "Nothing found. Try a larger town nearby, or type coordinates below.")]),
      );
    }, "main");
    const half = (label, name, most, signs) => {
      const number = field(label, { name, inputmode: "decimal", autocomplete: "off", maxlength: "10" });
      const side = el("select", { "aria-label": label + " side" }, ...signs.map((sign) => el("option", { value: sign }, sign)));
      return {
        node: el("div", { class: "pair" }, number, side),
        value() {
          const value = Number(number.querySelector("input").value.trim().replace(",", ".") || NaN);
          if (!(value >= 0 && value <= most)) throw new Refused(0, "coordinates", 0);
          return side.value === signs[0] ? value : -value;
        },
      };
    };
    const latitude = half("Latitude", "latitude", 90, ["north", "south"]);
    const longitude = half("Longitude", "longitude", 180, ["west", "east"]);
    page(
      "Where is the box?",
      el("p", {}, "The box looks this up in its own list. It asks no website. It saves only a rounded place."),
      wanted(town, find),
      results,
      el(
        "details",
        {},
        el("summary", {}, "Type coordinates instead"),
        wanted(latitude.node, longitude.node, act("Use these", async () => {
          const east = -longitude.value();
          await choose(latitude.value(), east);
        })),
      ),
    );
    return () => {};
  }

  const cardButton = () => {
    const holder = el("div", { class: "stack" });
    const toggle = el("button", { type: "button", "aria-expanded": "false" }, "Show the card code");
    toggle.addEventListener("click", () => {
      const open = !holder.firstChild;
      holder.replaceChildren(...(open ? [cardPicture(tools.card(), state.address, qr)] : []));
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "Hide the card code" : "Show the card code";
    });
    return el("section", {}, el("p", {}, "Take a photo of the card code, or write it down. You need it later to connect a phone or change anything."), toggle, holder);
  };

  /** The box's own screen while a phone does the work. */
  function waiting() {
    const hereNow = el("button", { type: "button", onclick: () => ((here = true), draw()) }, "Go on here instead");
    const warning = state.claimed ? el("p", { class: "why", role: "alert" }, CLAIMED) : null;
    if (state.phone) {
      screen(el("h1", {}, "Setup goes on on your phone"), warning, cardButton(), hereNow);
      return;
    }
    screen(
      el("h1", {}, "Scan this with your phone"),
      warning,
      el("p", {}, "The phone must be on the same Wi-Fi as the box. The code works for one phone, for ten minutes."),
      qr(state.address + "#" + phone.code),
      phone.address ? el("p", {}, "If that does not open, type this address on the phone:") : null,
      phone.address ? el("p", {}, el("strong", {}, phone.address)) : null,
      el("p", { class: "big" }, grouped(phone.code)),
      hereNow,
    );
  }

  function end(home) {
    stop();
    if (home && !own) {
      screen(el("h1", {}, "All done"), el("p", { role: "status" }, "The box is getting ready to listen. The birds appear here by themselves."));
      const wait = async () => {
        try {
          await json("GET", "/v1/feed");
          tools.birds();
        } catch {
          setTimeout(wait, 1500);
        }
      };
      return void setTimeout(wait, 1500);
    }
    screen(
      el("h1", {}, "All done"),
      el("p", { role: "status" }, own ? "The box is getting ready to listen. The birds appear here by themselves." : "The box is getting ready to listen. Its own screen shows the birds. This device can no longer reach the box."),
    );
  }

  function draw() {
    const step = chosen === "search" ? "place" : (chosen ?? state.step);
    shown = step;
    drawn = chosen ?? state.step;
    error.textContent = "";
    if (own && !here && (phone || state.phone)) {
      update = () => {};
      return waiting();
    }
    update = draws[step]();
    update();
  }

  const progress = el("div", { id: "model", role: "status" });
  function showModel() {
    const { state: phase, done, total, problem: why, checking } = state.model;
    progress.hidden = !["working", "failed"].includes(phase) || !root().querySelector(".steps");
    if (progress.hidden) return;
    root().querySelector("main").append(progress);
    const words = phase === "failed" ? MODEL[why] : checking ? "Checking the bird model…" : `Bird model: ${Math.floor((100 * done) / total)}% of ${Math.round(total / 1e6)} MB. You can go on.`;
    if (progress.dataset.words === words) return;
    progress.dataset.words = words;
    progress.replaceChildren(el("p", { class: phase === "failed" ? "why" : "" }, words), ...(phase === "failed" ? [act("Try the download again", () => answer("setup-model", state.terms, chosen))] : []));
  }
  const root = () => document.querySelector("#view");

  async function look() {
    clearTimeout(timer);
    if (stopped) return;
    try {
      const before = state;
      state = await json("GET", "/v1/setup");
      if (stopped) return;
      misses = 0;
      const moved = !before || ["step", "phone", "claimed"].some((key) => before[key] !== state[key]);
      const other = JSON.stringify(before?.place) !== JSON.stringify(state.place);
      const lending = phone && !here && !state.phone && !document.querySelector(".qr");
      if (moved || other || lending || (chosen ?? state.step) !== drawn) draw();
      else update();
      showModel();
    } catch (reason) {
      if (stopped) return;
      if ([401, 403, 404].includes(reason.status)) return leave(reason);
      if (!state || ++misses > 2) error.textContent = problem(reason);
      if (!state) return leave(reason);
    }
    timer = setTimeout(look, state?.test.state === "running" ? 300 : 2000);
  }
  look();
  return { stop };
}
