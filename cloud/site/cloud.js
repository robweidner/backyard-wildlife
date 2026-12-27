// The sharing site. Talks to one service, set in config.js by build.py.
import { ask, el, field, Refused, watch } from "./view.js";

const { service, key } = window.yardChorus;
const SAVED = "yard-chorus-session";
const PROBLEMS = {
  not_found: "That was not found. It may have been removed or have expired.",
  not_allowed: "Only the owner can do that.",
  slow_down: "Too many tries. Wait a few minutes, then try again.",
  too_many: "This box has reached its limit of invited people.",
  bad_request: "Check what you typed and try again.",
};
const problem = (error) =>
  PROBLEMS[error.code] ?? "The service did not answer. Try again in a minute.";

const root = document.querySelector("#view");
const menu = document.querySelector("#menu");
let view = null;

const saved = () => {
  try {
    const session = JSON.parse(localStorage.getItem(SAVED));
    return typeof session?.access_token === "string" ? session : null;
  } catch {
    return null;
  }
};
const save = (session) =>
  session
    ? localStorage.setItem(
        SAVED,
        JSON.stringify({
          access_token: session.access_token,
          refresh_token: session.refresh_token,
          email: session.user?.email ?? session.email,
        }),
      )
    : localStorage.removeItem(SAVED);

async function send(path, { method = "POST", body, token } = {}) {
  const response = await fetch(service + path, {
    method,
    cache: "no-store",
    redirect: "error",
    credentials: "omit",
    headers: {
      apikey: key,
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.ok) return response;
  const reply = await response.json().catch(() => null);
  const code = reply?.error?.code ?? reply?.message;
  // File storage answers 400 for a file that is gone or not allowed.
  const status = path.startsWith("/storage/") && response.status === 400 ? 404 : response.status;
  throw new Refused(status, typeof code === "string" ? code : "unavailable", Number(reply?.error?.retry_after_s) || 0);
}

let renewing = null;
async function renew(old) {
  const now = saved();
  if (now && now.access_token !== old) return; // another tab already did it
  if (!now) throw new Refused(401, "not_paired", 0);
  let response;
  try {
    response = await send("/auth/v1/token?grant_type=refresh_token", {
      body: { refresh_token: now.refresh_token },
    });
  } catch (error) {
    if (error instanceof Refused && error.status >= 400 && error.status < 500 && error.status !== 429)
      throw new Refused(401, "not_paired", 0);
    throw error;
  }
  save(await response.json());
}

/** Sends a request as the signed-in person, renewing the sign-in once. */
async function mine(path, options = {}) {
  const token = saved()?.access_token;
  if (!token) throw new Refused(401, "not_paired", 0);
  try {
    return await send(path, { ...options, token });
  } catch (error) {
    // The service decides when a sign-in is old, not this device's clock.
    if (error.status !== 401) throw error;
    renewing ??= renew(token).finally(() => (renewing = null));
    await renewing;
    return send(path, { ...options, token: saved()?.access_token });
  }
}
async function rpc(name, args = {}) {
  const response = await mine("/rest/v1/rpc/" + name, { body: args });
  return response.status === 204 ? null : response.json();
}

function screen(...parts) {
  view?.stop();
  view = null;
  menu.hidden = true;
  root.replaceChildren(el("main", { class: "card" }, ...parts));
  const heading = root.querySelector("h1");
  heading?.setAttribute("tabindex", "-1");
  heading?.focus();
}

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
      if (reason.status === 401 && saved()) return leave();
      error.textContent = problem(reason);
    } finally {
      button.disabled = false;
    }
  });
  return made;
}

function signIn() {
  screen(
    el("h1", {}, "Sign in"),
    el("p", {}, "Sharing is private. You need to own a box or have an invitation."),
    form(
      async ({ email }) => {
        const address = email.trim().toLowerCase();
        await send("/functions/v1/sign-in", { body: { v: 1, email: address } });
        enterCode(address);
      },
      "Email me a code",
      field("Email address", { name: "email", type: "email", autocomplete: "email", maxlength: "254" }),
    ),
  );
}

function enterCode(email) {
  screen(
    el("h1", {}, "Check your email"),
    el("p", {}, `If ${email} can use this site, a six-digit code is on its way. It works for ten minutes. If you asked in the last ten minutes, use the code from then.`),
    form(
      async ({ code }) => {
        let response;
        try {
          response = await send("/auth/v1/verify", {
            body: { type: "email", email, token: code.replace(/\s/g, "") },
          });
        } catch (error) {
          if (error.status === 429 || error.status >= 500 || !error.status) throw error;
          throw new Refused(400, "bad_request", 0);
        }
        save(await response.json());
        begin();
      },
      "Sign in",
      field("Six-digit code", { name: "code", class: "code", inputmode: "numeric", autocomplete: "one-time-code", pattern: "\\s*(\\d\\s*){6}", maxlength: "10" }),
    ),
    el("button", { type: "button", onclick: signIn }, "Use another address"),
  );
}

function leave() {
  save(null);
  signIn();
}
async function signOut() {
  // Ends this sign-in at the service too, but never keeps someone signed in.
  await mine("/auth/v1/logout?scope=local").catch(() => {});
  leave();
}
const signOutButton = () => el("button", { type: "button", onclick: signOut }, "Sign out");

async function begin() {
  if (!saved()) return signIn();
  try {
    await rpc("accept_invitations");
    if (document.body.dataset.page === "link") return approve();
    const stations = await rpc("my_stations");
    if (stations.length === 1) return watchBirds(stations[0], stations);
    choose(stations);
  } catch (error) {
    if (error.status === 401) return leave();
    screen(
      el("h1", {}, "The service did not answer"),
      el("button", { class: "main", type: "button", onclick: begin }, "Try again"),
      signOutButton(),
    );
  }
}

function choose(stations) {
  screen(
    el("h1", {}, stations.length ? "Choose a box" : "No boxes yet"),
    stations.length
      ? el(
          "ul",
          { class: "plain" },
          ...stations.map((station) =>
            el("li", {}, el("button", { type: "button", onclick: () => watchBirds(station, stations) }, station.name)),
          ),
        )
      : el("p", {}, "To share your own box, turn on sharing in its settings at home. Then type the code it shows on this site."),
    el("div", { class: "row" }, el("a", { href: "link.html" }, "Type a box's code")),
    signOutButton(),
  );
}

function watchBirds(station, stations) {
  view?.stop();
  const args = { station: station.station_id };
  const sure = async (title, body, work) => {
    if (!(await ask({ title, body: [body], yes: "Delete" }))) return;
    try {
      await work();
    } catch (error) {
      if (error.status === 401) return leave();
      ask({ title: "Not deleted", body: [problem(error)], no: null });
    }
  };
  const owner = [
    {
      label: "Delete sound",
      when: (s) => s.clip === "ready",
      run: (s) =>
        sure("Delete this sound?", "It disappears for everyone at once.", async () => {
          await rpc("delete_clip", { ...args, sighting: s.id });
          view?.forget(s.id, false);
        }),
    },
    {
      label: "Delete sighting",
      when: () => true,
      run: (s) =>
        sure("Delete this sighting?", "The bird and its sound disappear from this site. They stay on the box at home.", async () => {
          await rpc("delete_sighting", { ...args, sighting: s.id });
          view?.forget(s.id, true);
        }),
    },
  ];
  view = watch(root, {
    every: 30000,
    feed: () => rpc("feed", args),
    clip: async (id) =>
      (await mine(`/storage/v1/object/authenticated/clips/${station.station_id}/${id}.wav`, { method: "GET" })).arrayBuffer(),
    actions: station.role === "owner" ? owner : [],
    lost: (error) => (error.status === 401 ? leave() : begin()),
  });
  menu.replaceChildren(
    ...[
      station.role === "owner" &&
        el("button", { type: "button", onclick: () => manage(station, stations) }, "People and deleting"),
      stations.length > 1 && el("button", { type: "button", onclick: () => choose(stations) }, "Other boxes"),
      signOutButton(),
    ].filter(Boolean),
  );
  menu.hidden = false;
}

async function manage(station, stations, message = "") {
  const args = { station: station.station_id };
  let people;
  try {
    people = await rpc("people", args);
  } catch (error) {
    if (error.status === 401) return leave();
    return void ask({ title: "People and deleting", body: [problem(error)], no: null });
  }
  const error = el("p", { class: "error", role: "alert" }, message);
  const act = (label, question, work, kind = "") => {
    const button = el("button", { type: "button", class: kind }, label);
    button.addEventListener("click", async () => {
      if (!(await ask(question))) return;
      button.disabled = true;
      try {
        await work();
      } catch (reason) {
        if (reason.status === 401) return leave();
        error.textContent = problem(reason);
        error.scrollIntoView({ block: "nearest" });
      } finally {
        button.disabled = false;
      }
    });
    return button;
  };
  screen(
    el("h1", {}, station.name),
    error,
    el("button", { class: "main", type: "button", onclick: () => watchBirds(station, stations) }, "Back to the birds"),
    el(
      "section",
      {},
      el("h2", {}, "People"),
      people.length
        ? el(
            "ul",
            { class: "plain" },
            ...people.map((person) =>
              el(
                "li",
                {},
                el("span", {}, person.email + (person.invited ? " (invited)" : "")),
                act(
                  "Remove",
                  { title: `Remove ${person.email}?`, body: ["They can no longer see or play anything here. Anything they already saved stays with them."], yes: "Remove" },
                  async () => {
                    await rpc("remove_person", { ...args, email: person.email });
                    await manage(station, stations);
                  },
                ),
              ),
            ),
          )
        : el("p", {}, "Only you can see this box."),
      form(
        async ({ email }) => {
          const address = email.trim().toLowerCase();
          await rpc("invite", { ...args, email: address });
          await manage(station, stations, "");
        },
        "Invite",
        field("Email address to invite", { name: "email", type: "email", maxlength: "254", autocomplete: "off" }),
      ),
      el("p", {}, "No message is sent. Ask them to open this site and sign in with that address within 7 days."),
      el("p", {}, "People you invite can see every shared bird. If sound clips are on, they can play them, save them and pass them on. Clips can contain voices."),
    ),
    el(
      "section",
      {},
      el("h2", {}, "Deleting"),
      el("p", {}, "To delete one bird or sound, go back and select it."),
      act(
        "Delete all sound clips",
        { title: "Delete all sound clips?", body: ["They disappear for everyone at once. New clips can still arrive while clips are turned on at the box."], yes: "Delete" },
        async () => {
          await rpc("delete_clips", args);
          await manage(station, stations, "All clips were deleted.");
        },
      ),
      act(
        "Delete this box from the site",
        { title: "Delete everything shared?", body: ["This deletes the box's birds, sounds, viewers and invitations here, and ends sharing. The box keeps working at home."], yes: "Delete" },
        async () => {
          await rpc("delete_station", args);
          await begin();
        },
        "risk",
      ),
    ),
  );
}

function approve() {
  const link = async ({ code }) => {
    await rpc("answer_link", { code: code.toUpperCase().replace(/[^A-Z0-9]/g, ""), allow: true });
    screen(
      el("h1", {}, "One step left"),
      el("p", {}, "Go back to the box's own page at home. It shows part of your address. Confirm it there to start sharing."),
      el("a", { href: "index.html" }, "See your boxes"),
    );
  };
  screen(
    el("h1", {}, "Link a box"),
    el("p", {}, `You are signed in as ${saved()?.email ?? "this account"}. Type the code shown in your box's settings.`),
    el("p", {}, "Only type a code from a box that is yours."),
    form(link, "Link this box", field("Code", { name: "code", class: "code", maxlength: "12", autocomplete: "off", autocapitalize: "characters", spellcheck: "false" })),
    signOutButton(),
  );
}

begin();
