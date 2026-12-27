// The whole sharing service, on this computer, with made-up homes.
// Start it first: cloud/tests/local.sh start. Then: cloud/tests/local.sh test
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chirp, digest, example, newId, withExtras } from "./shared.mjs";

const cloud = fileURLToPath(new URL("..", import.meta.url));
const status = JSON.parse(execFileSync("supabase", ["status", "--workdir", cloud, "-o", "json"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }));
const URL_ = status.API_URL;
const PUBLIC = status.PUBLISHABLE_KEY ?? status.ANON_KEY;
const SECRET = status.SECRET_KEY ?? status.SERVICE_ROLE_KEY;
const MAIL = status.MAILPIT_URL ?? status.INBUCKET_URL;
for (const address of [URL_, MAIL, status.DB_URL]) assert.match(address, /^\w+:\/\/([^@/]*@)?127\.0\.0\.1:554\d\d/, "Only the local service may be tested");
const TOKEN = readFileSync(cloud + "supabase/functions/.env", "utf8").match(/CLEANUP_TOKEN=(\w+)/)[1];

const sql = (text) => execFileSync("psql", [status.DB_URL, "-qAtX", "-v", "ON_ERROR_STOP=1", "-c", text], { encoding: "utf8" }).trim();
const now = () => Math.floor(Date.now() / 1000);
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function http(path, { method = "POST", body, token, key = PUBLIC, headers = {} } = {}) {
  const raw = body instanceof Uint8Array;
  const response = await fetch(URL_ + path, {
    method,
    redirect: "manual",
    headers: {
      ...(key ? { apikey: key } : {}),
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(body !== undefined && !raw ? { "Content-Type": "application/json" } : {}),
      ...headers,
    },
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
  });
  const data = Buffer.from(await response.arrayBuffer());
  let json = null;
  try {
    json = JSON.parse(data);
  } catch {
    // Not every answer is JSON.
  }
  return { status: response.status, json, data, headers: response.headers };
}
const rpc = (name, args, token) => http("/rest/v1/rpc/" + name, { body: args ?? {}, token });
const file = (station, id, token) => http(`/storage/v1/object/authenticated/clips/${station}/${id}.wav`, { method: "GET", token });
const cleanup = (token = TOKEN) => http("/functions/v1/cleanup", { body: {}, headers: { "X-Cleanup-Token": token } });
/** Is the file in storage at all? Asked with the service's own key. */
const stored = async (station, id) => (await http(`/storage/v1/object/authenticated/clips/${station}/${id}.wav`, { method: "GET", key: SECRET })).status === 200;

const mail = async (email) => (await (await fetch(`${MAIL}/api/v1/search?query=${encodeURIComponent("to:" + email)}`)).json()).messages;
const askCode = (email) => http("/functions/v1/sign-in", { body: { v: 1, email } });
async function signIn(email) {
  const seen = (await mail(email)).length;
  assert.equal((await askCode(email)).status, 200);
  for (let n = 0; n < 100; n++) {
    const messages = await mail(email);
    if (messages.length > seen) {
      const text = await (await fetch(`${MAIL}/api/v1/message/${messages[0].ID}`)).json();
      const code = (text.Text + text.HTML).match(/\b\d{6}\b/)[0];
      const reply = await http("/auth/v1/verify", { body: { type: "email", email, token: code } });
      assert.equal(reply.status, 200, JSON.stringify(reply.json));
      return { email, id: reply.json.user.id, token: reply.json.access_token };
    }
    await pause(100);
  }
  assert.fail("No code arrived for " + email);
}

/** What a box would send. */
class Box {
  constructor(id, key) {
    Object.assign(this, { id, key });
  }
  send(method, path, body, headers = {}) {
    return http("/functions/v1/box" + path, {
      method,
      body,
      key: null,
      token: this.key,
      headers: { "X-Station": this.id, ...headers },
    });
  }
  confirm() {
    return this.send("POST", "/v1/box/confirm", { v: 1 });
  }
  events(sightings, change = {}) {
    const message = { ...example("events"), sent_at: now(), sightings, ...change };
    message.station.last_heard = now();
    return this.send("POST", "/v1/box/events", message);
  }
  consent(clips, at = now() - 3600) {
    return this.send("POST", "/v1/box/consent", { v: 1, clips, text_version: "2026-12-draft-1", at });
  }
  clip(id, data = chirp(), hash = digest(data), type = "audio/wav") {
    return this.send("PUT", "/v1/box/clips/" + id, data, { "Content-Type": type, "X-Content-SHA256": hash });
  }
}
const start = (headers = {}) => http("/functions/v1/box/v1/link/start", { key: null, headers });
/** One of the box function's own calls, made directly. */
const inner = (name, box, args = {}) =>
  http("/rest/v1/rpc/" + name, { key: SECRET, body: { station: box.id, key_hash: "\\x" + digest(box.key), ...args } });
// Everything here comes from one address, so the limits per sender are raised.
const WIDE = "asks_an_hour = 100000, links_an_hour = 100000";
const poll = (device_code) => http("/functions/v1/box/v1/link/poll", { key: null, body: { v: 1, device_code } });
async function link(person) {
  const { json } = await start();
  assert.equal((await rpc("answer_link", { code: json.user_code.replace("-", ""), allow: true }, person.token)).status, 204);
  const { json: reply } = await poll(json.device_code);
  assert.equal(reply.status, "approved");
  return { box: new Box(reply.station_id, reply.station_key), reply };
}
const bird = (id = newId(), at = now() - 60) => ({ id, at, species: "Cardinalis cardinalis", name: "Northern Cardinal" });
async function home(person) {
  const { box } = await link(person);
  assert.equal((await box.confirm()).status, 204);
  assert.equal((await box.consent(true)).status, 204);
  return box;
}
/** Adds a sighting with a clip and returns its id. */
async function sing(box, at) {
  const sighting = bird(newId(), at);
  assert.deepEqual((await box.events([sighting])).json.accepted, [sighting.id]);
  const reply = await box.clip(sighting.id);
  assert.equal(reply.status, 204, JSON.stringify(reply.json));
  return sighting.id;
}
const refused = (reply, status, code) => {
  assert.equal(reply.status, status, JSON.stringify(reply.json));
  assert.equal(reply.json?.error?.code ?? reply.json?.message, code);
};
const seen = async (station, person) => (await rpc("feed", { station }, person.token)).json;
const clipOf = async (station, person, id) => (await seen(station, person)).sightings.find((s) => s.id === id)?.clip;

const run = newId().slice(0, 8);
const address = (name) => `${name}-${run}@example.com`;
let anna, ben, viewer, stranger, a, b;

before(async () => {
  sql(`insert into public.approved_owners (email) values ('${address("anna")}'), ('${address("ben")}');
       update public.service set paused = false, clips_paused = false, ended = false, events_gap_s = 0, notice = null, ${WIDE}`);
  [anna, ben] = await Promise.all([signIn(address("anna")), signIn(address("ben"))]);
  [a, b] = [await home(anna), await home(ben)];
  // Ben invites a viewer, and also someone who later has no place anywhere.
  for (const name of ["viewer", "stranger"]) assert.equal((await rpc("invite", { station: b.id, email: address(name) }, ben.token)).status, 204);
  [viewer, stranger] = await Promise.all([signIn(address("viewer")), signIn(address("stranger"))]);
  assert.equal((await rpc("accept_invitations", {}, viewer.token)).json, 1);
  assert.equal((await rpc("remove_person", { station: b.id, email: stranger.email }, ben.token)).status, 204);
});

test("an unknown address gets the same answer and no email", async () => {
  const unknown = address("nobody");
  const [known, other] = [await askCode(anna.email), await askCode(unknown)];
  assert.deepEqual([other.status, other.json], [known.status, known.json]);
  await pause(1500);
  assert.equal((await mail(unknown)).length, 0);
  assert.equal(sql(`select count(*) from auth.users where email = '${unknown}'`), "0");
  for (const [path, body] of [["signup", { email: unknown, password: "a long password 1" }], ["otp", { email: unknown, create_user: true }]])
    assert((await http("/auth/v1/" + path, { body })).status >= 400, path + " must stay closed");
});

test("one address gets one code at a time, however often anyone asks", async () => {
  const [known, unknown] = [address("often"), address("never")];
  sql(`insert into public.approved_owners (email) values ('${known}')`);
  const replies = await Promise.all(Array.from({ length: 12 }, (_, n) => askCode(n % 4 === 3 ? unknown : known)));
  for (const reply of replies) assert.deepEqual([reply.status, reply.json], [200, { v: 1 }]);
  await pause(2500);
  await askCode(known);
  // The service's own address for codes must not cancel the live one either.
  await http("/auth/v1/otp", { body: { email: known, create_user: false } });
  await pause(1500);
  const messages = await mail(known);
  assert.equal(messages.length, 1);
  assert.equal((await mail(unknown)).length, 0);
  const text = await (await fetch(`${MAIL}/api/v1/message/${messages[0].ID}`)).json();
  const code = (text.Text + text.HTML).match(/\b\d{6}\b/)[0];
  const reply = await http("/auth/v1/verify", { body: { type: "email", email: known, token: code } });
  assert.equal(reply.status, 200, "The first code must still work: " + JSON.stringify(reply.json));
  // Once it is used, another device can ask at once.
  assert((await signIn(known)).token);
});

test("one sender is limited, whatever address it asks for or claims", async () => {
  const spoof = () => ({ "X-Real-IP": `203.0.113.${Math.floor(Math.random() * 250)}`, "X-Forwarded-For": "198.51.100.7" });
  const ask = (email) => http("/functions/v1/sign-in", { body: { v: 1, email }, headers: spoof() });
  sql("delete from public.senders; update public.service set asks_an_hour = 3, links_an_hour = 2");
  try {
    for (let n = 0; n < 3; n++) assert.equal((await ask(address("nobody" + n))).status, 200);
    const [known, unknown] = [await ask(anna.email), await ask(address("nobody"))];
    refused(known, 429, "slow_down");
    assert.deepEqual([known.status, known.json], [unknown.status, unknown.json]);
    for (let n = 0; n < 2; n++) assert.equal((await start(spoof())).status, 200);
    refused(await start(spoof()), 429, "slow_down");
    // The false addresses changed nothing: the gateway's own value is used.
    // Only a keyed hash is kept, and only for an hour.
    assert.equal(sql("select count(distinct who) || ' ' || min(octet_length(who)) || ' ' || count(*) from public.senders"), "1 32 5");
    sql("update public.senders set at = at - 3600");
    assert.equal((await cleanup()).status, 200);
    assert.equal(sql("select count(*) from public.senders"), "0");
    assert.equal((await start()).status, 200);
  } finally {
    sql(`update public.service set ${WIDE}`);
  }
});

test("links, stations and invitations stay within their limits", async () => {
  sql("insert into public.links (device_hash, user_code, expires_at) select decode(lpad(to_hex(n), 64, '0'), 'hex'), 'full' || n, private.now_s() + 600 from generate_series(1, 200) n");
  try {
    refused(await start(), 429, "slow_down");
  } finally {
    sql("delete from public.links where user_code like 'full%'");
  }
  const many = address("many");
  sql(`insert into public.approved_owners (email) values ('${many}')`);
  const person = await signIn(many);
  sql(`insert into public.stations (id, owner) select md5('${run}' || n), '${person.id}' from generate_series(1, 5) n`);
  const { json } = await start();
  const answer = { code: json.user_code.replace("-", ""), allow: true };
  refused(await rpc("answer_link", answer, person.token), 403, "too_many");
  sql(`delete from public.stations where id = md5('${run}1')`);
  assert.equal((await rpc("answer_link", answer, person.token)).status, 204);

  const guest = address("late");
  const may = () => sql(`select public.may_sign_in('${guest}')`);
  sql(`insert into public.invitations (station_id, email, expires_at) values ('${b.id}', '${guest}', private.now_s() + 60)`);
  assert.equal(may(), "t");
  sql(`update public.invitations set expires_at = private.now_s() - 1 where email = '${guest}'`);
  assert.equal(may(), "f");
  sql(`delete from public.invitations where email = '${guest}'`);
});

test("a clip on its way is not stored after the owner's change", async () => {
  const box = await home(ben);
  const [one, two, three, waiting] = [bird(), bird(), bird(), bird()];
  await box.events([one, two, three, waiting]);
  const begin = async (sighting) => assert.equal((await inner("box_clip_start", box, { sighting })).json, false);
  for (const s of [one, two, three]) await begin(s.id);
  await rpc("delete_clip", { station: box.id, sighting: one.id }, ben.token);
  refused(await inner("box_clip_done", box, { sighting: one.id }), 404, "not_found");
  await box.consent(false);
  refused(await inner("box_clip_done", box, { sighting: two.id }), 403, "consent_needed");
  await box.consent(true);
  // "Delete all clips" also covers what is being uploaded or still waits.
  assert.equal((await rpc("delete_clips", { station: box.id }, ben.token)).status, 204);
  refused(await inner("box_clip_done", box, { sighting: three.id }), 404, "not_found");
  refused(await box.clip(waiting.id), 404, "not_found");
  assert.equal(sql(`select count(*) from public.clips where station_id = '${box.id}'`), "0");
  await pause(1100);
  await sing(box, now()); // a bird heard later is shared as before
  // A restored backup remembers it as well.
  sql(`update public.stations set clips_deleted_before = 0 where id = '${box.id}'`);
  const items = [{ what: "clips", station_id: box.id, item: null, at: now() }];
  await http("/rest/v1/rpc/reapply", { key: SECRET, body: { items } });
  refused(await box.clip(waiting.id), 404, "not_found");
});

test("a box is linked once, by an approved person, and confirmed at home", async () => {
  const { json: started } = await start();
  assert.deepEqual(Object.keys(started).sort(), Object.keys(example("link-start-reply")).sort());
  assert.equal((await poll(started.device_code)).json.status, "pending");
  const code = started.user_code.replace("-", "");
  refused(await rpc("answer_link", { code, allow: true }, viewer.token), 403, "not_allowed");
  refused(await rpc("answer_link", { code: "BBBBBBBB", allow: true }, anna.token), 404, "not_found");
  assert.equal((await rpc("answer_link", { code, allow: false }, anna.token)).status, 204);
  assert.equal((await poll(started.device_code)).json.status, "denied");

  const { box, reply } = await link(anna);
  assert.deepEqual(Object.keys(reply).sort(), Object.keys(example("link-poll-reply")).sort());
  assert.equal(reply.account_hint, "a…@example.com");
  assert.equal(sql(`select encode(hash, 'hex') from public.station_keys where station_id = '${box.id}'`), digest(box.key));
  refused(await box.events([bird()]), 403, "unconfirmed");
  refused(await box.consent(true), 403, "unconfirmed");
  assert(!(await rpc("my_stations", {}, anna.token)).json.some((s) => s.station_id === box.id));
  assert.equal((await box.confirm()).status, 204);
  assert.equal((await box.events([bird()])).status, 200);

  const nonce = newId();
  const hello = await http("/functions/v1/box/v1/box/hello", { key: null, body: { v: 1, station_id: box.id, nonce } });
  const proof = createHmac("sha256", Buffer.from(digest(box.key), "hex")).update(["yc-cloud-1", new URL(URL_).host, box.id, nonce].join("\n")).digest("hex");
  assert.deepEqual(hello.json, { v: 1, proof });
  // The host in the proof never comes from the request.
  const moved = await http("/functions/v1/box/v1/box/hello", { key: null, headers: { "X-Forwarded-Host": "evil.example.org" }, body: { v: 1, station_id: box.id, nonce } });
  assert.deepEqual(moved.json, { v: 1, proof });
  refused(await http("/functions/v1/box/v1/box/hello", { key: null, body: { v: 1, station_id: newId(), nonce } }), 401, "bad_key");
  // Erasing from the box ends everything, including the key.
  assert.equal((await box.send("DELETE", "/v1/box")).status, 204);
  refused(await box.events([bird()]), 401, "bad_key");
  refused(await rpc("feed", { station: box.id }, anna.token), 404, "not_found");
});

test("the protocol's examples are accepted, and refused with one extra field", async () => {
  const shift = now() - example("events").sent_at;
  const message = example("events");
  message.sent_at += shift;
  message.station.last_heard += shift;
  message.sightings[0].at += shift;
  const reply = await a.send("POST", "/v1/box/events", message);
  assert.deepEqual(reply.json, example("events-reply"));
  assert.equal((await a.send("POST", "/v1/box/consent", example("consent"))).status, 204);
  for (const extra of withExtras(message)) refused(await a.send("POST", "/v1/box/events", extra), 400, "unknown_field");
  for (const extra of withExtras(example("consent"))) refused(await a.send("POST", "/v1/box/consent", extra), 400, "unknown_field");
  const error = (await a.send("POST", "/v1/box/events", {})).json;
  assert.deepEqual(error, { v: 1, error: { code: "bad_request" } });

  const feed = await seen(a.id, anna);
  const shape = example("feed");
  assert.deepEqual(Object.keys(feed).sort(), Object.keys(shape).sort());
  assert.deepEqual(feed.station, message.station);
  assert.deepEqual(feed.sightings.at(-1), { ...message.sightings[0], clip: "none" });
});

test("times, repeats, sensitive species and size are checked", async () => {
  const good = bird();
  const late = bird(newId(), now() - 49 * 3600);
  const early = bird(newId(), now() + 600);
  const secret = { ...bird(), species: "Grus americana" };
  assert.equal(sql("select string_agg(species, ', ' order by species) from public.sensitive_species"), "Centrocercus minimus, Dryobates borealis, Falco rusticolus, Grus americana, Gymnogyps californianus, Leuconotopicus borealis, Setophaga chrysoparia, Strix nebulosa, Strix occidentalis, Vireo atricapilla");
  const { json } = await a.events([good, late, early, secret, good]);
  assert.deepEqual(json.accepted, [good.id]);
  assert.deepEqual(json.rejected.sort(), [late.id, early.id, secret.id].sort());
  assert.deepEqual((await a.events([{ ...good, species: "Changed species" }])).json.accepted, [good.id]);
  assert.equal((await seen(a.id, anna)).sightings.filter((s) => s.id === good.id && s.species === good.species).length, 1);
  refused(await a.send("POST", "/v1/box/events", Buffer.alloc(65537, 32), { "Content-Type": "application/json" }), 413, "too_large");
  refused(await a.send("POST", "/v1/box/events", Buffer.from("{}"), { "Content-Type": "text/plain" }), 400, "bad_request");
  sql(`update public.stations set last_contact = last_contact - 1501 where id = '${a.id}'`);
  assert.equal((await seen(a.id, anna)).station.state, "offline");
});

test("one home cannot read or change another", async () => {
  const id = await sing(b);
  sql(`insert into public.invitations (station_id, email) values ('${b.id}', '${address("friend")}')`);
  const snapshot = () => sql(`select jsonb_build_object(
    'station', (select to_jsonb(s) from public.stations s where id = '${b.id}'),
    'sightings', (select count(*) from public.sightings where station_id = '${b.id}'),
    'clips', (select count(*) from public.clips where station_id = '${b.id}'),
    'members', (select count(*) from public.members where station_id = '${b.id}'),
    'invitations', (select count(*) from public.invitations where station_id = '${b.id}'),
    'consents', (select count(*) from public.consents where station_id = '${b.id}'),
    'refused', (select count(*) from public.refused where station_id = '${b.id}'))`);
  const before = snapshot();
  const people = [["another owner", anna.token], ["someone with no place", stranger.token], ["nobody", undefined]];

  // Every function a page can call, aimed at home B.
  const calls = {
    feed: {}, people: {}, invite: { email: address("spy") }, remove_person: { email: viewer.email },
    delete_clip: { sighting: id }, delete_clips: {}, delete_sighting: { sighting: id }, delete_station: {},
  };
  const open = sql(`select string_agg(p.proname, ',' order by p.proname) from pg_proc p where p.pronamespace = 'public'::regnamespace and has_function_privilege('authenticated', p.oid, 'execute')`);
  assert.deepEqual(open.split(","), [...Object.keys(calls), "accept_invitations", "answer_link", "my_stations"].sort());
  assert.equal(sql(`select count(*) from pg_proc p where p.pronamespace in ('public'::regnamespace, 'private'::regnamespace) and has_function_privilege('anon', p.oid, 'execute')`), "0");
  for (const [who, token] of people) {
    for (const [name, args] of Object.entries(calls)) {
      const reply = await rpc(name, { station: b.id, ...args }, token);
      if (token) refused(reply, 404, "not_found");
      else assert([401, 403, 404].includes(reply.status), `${who} called ${name}: ${reply.status}`);
    }
  }
  // An invited person can look, and nothing more.
  for (const [name, args] of Object.entries(calls)) {
    const reply = await rpc(name, { station: b.id, ...args }, viewer.token);
    if (name === "feed") assert.equal(reply.status, 200);
    else refused(reply, 403, "not_allowed");
  }
  assert.deepEqual((await rpc("my_stations", {}, stranger.token)).json, []);

  // Every table, read and written directly.
  const tables = sql(`select string_agg(c.relname || ':' || c.relrowsecurity, ',') from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'v', 'm', 'p')`).split(",");
  assert(tables.length >= 15);
  for (const entry of tables) {
    const [table, rules] = entry.split(":");
    assert.equal(rules, "true", table + " has no row rules");
    const column = sql(`select string_agg(column_name, ',') from information_schema.columns where table_schema = 'public' and table_name = '${table}'`).split(",");
    const filter = column.includes("station_id") ? `station_id=eq.${b.id}` : table === "stations" ? `id=eq.${b.id}` : `${column[0]}=not.is.null`;
    // A value of the right type, so that only the missing right can refuse it.
    const change = column.includes("station_id") ? { station_id: a.id } : { [column.at(-1)]: null };
    for (const [who, token] of [...people, ["a viewer", viewer.token]]) {
      const read = await http(`/rest/v1/${table}?${filter}`, { method: "GET", token });
      if (who !== "a viewer") assert(read.status >= 400 || read.json.length === 0, `${who} read ${table}`);
      else assert(read.status >= 400 || ["stations", "sightings", "clips", "consents", "refused"].includes(table), `${who} read ${table}`);
      for (const [method, body] of [["POST", {}], ["PATCH", change], ["DELETE", undefined]]) {
        const write = await http(`/rest/v1/${table}${method === "POST" ? "" : "?" + filter}`, { method, body, token });
        assert([401, 403, 404].includes(write.status), `${who} ${method} ${table}: ${write.status}`);
      }
    }
  }

  assert.equal(sql(`select count(*) from information_schema.table_privileges where table_schema in ('public', 'private') and (grantee in ('anon', 'PUBLIC') or (grantee = 'authenticated' and privilege_type <> 'SELECT'))`), "0");

  // Every way to reach a file.
  const path = `${b.id}/${id}.wav`;
  assert.equal((await file(b.id, id, ben.token)).status, 200);
  for (const [who, token] of [...people, ["a viewer", viewer.token], ["the owner", ben.token]]) {
    const may = who === "a viewer" || who === "the owner";
    if (!may) assert.notEqual((await file(b.id, id, token)).status, 200, who + " played a clip");
    const tries = {
      sign: http(`/storage/v1/object/sign/clips/${path}`, { body: { expiresIn: 60 }, token }),
      "sign many": http("/storage/v1/object/sign/clips", { body: { expiresIn: 60, paths: [path] }, token }),
      public: http(`/storage/v1/object/public/clips/${path}`, { method: "GET", token }),
      upload: http(`/storage/v1/object/clips/${b.id}/${newId()}.wav`, { body: chirp(), token, headers: { "Content-Type": "audio/wav" } }),
      replace: http(`/storage/v1/object/clips/${path}`, { method: "PUT", body: chirp(), token, headers: { "Content-Type": "audio/wav" } }),
      copy: http("/storage/v1/object/copy", { body: { bucketId: "clips", sourceKey: path, destinationKey: `${a.id}/${id}.wav` }, token }),
      move: http("/storage/v1/object/move", { body: { bucketId: "clips", sourceKey: path, destinationKey: `${a.id}/${id}.wav` }, token }),
    };
    for (const [name, reply] of Object.entries(tries)) {
      const { status, json } = await reply;
      const link = JSON.stringify(json ?? "").includes("token=");
      assert(!link && (status >= 400 || name === "sign many"), `${who} could ${name}: ${status} ${JSON.stringify(json)}`);
    }
    // Deleting answers with the list of files that went, which must be empty.
    const remove = await http("/storage/v1/object/clips", { method: "DELETE", body: { prefixes: [path] }, token });
    assert(remove.status >= 400 || remove.json.length === 0, who + " deleted a file");
    const list = await http("/storage/v1/object/list/clips", { body: { prefix: may ? "" : b.id }, token });
    assert(list.status >= 400 || list.json.length === 0, who + " listed files");
    const records = await http("/storage/v1/object/list/deletions", { body: { prefix: "" }, token });
    assert(records.status >= 400 || records.json.length === 0, who + " listed the deletion records");
  }
  assert(await stored(b.id, id));

  // A box's key opens only its own station, and is not a sign-in.
  const thief = new Box(b.id, a.key);
  for (const reply of [thief.confirm(), thief.events([bird()]), thief.consent(false), thief.clip(id), thief.send("DELETE", "/v1/box")])
    refused(await reply, 401, "bad_key");
  for (const name of ["feed", "people", "invite"]) assert((await rpc(name, { station: a.id, email: "x@example.com" }, a.key)).status >= 400);
  for (const key of ["", "x".repeat(43), "A".repeat(100)]) refused(await new Box(b.id, key).events([]), 401, "bad_key");
  // The same clip name under another home reaches that home's own folder only.
  refused(await a.clip(id), 409, "sighting_first");
  assert.equal(snapshot(), before);
});

test("a removed viewer loses the birds and the sounds at the next request", async () => {
  const id = await sing(b);
  assert.equal((await seen(b.id, viewer)).sightings.some((s) => s.id === id && s.clip === "ready"), true);
  const played = await file(b.id, id, viewer.token);
  assert.equal(digest(played.data), digest(chirp()));
  assert.equal(played.headers.get("content-type"), "audio/wav");
  assert.match(played.headers.get("cache-control"), /no-store/);
  assert.match(played.headers.get("cache-control"), /private/);
  assert.equal((await rpc("remove_person", { station: b.id, email: viewer.email.toUpperCase() }, ben.token)).status, 204);
  refused(await rpc("feed", { station: b.id }, viewer.token), 404, "not_found");
  assert.notEqual((await file(b.id, id, viewer.token)).status, 200);
  // The old invitation was used up, so it cannot bring them back.
  assert.equal((await rpc("accept_invitations", {}, viewer.token)).json, 0);
  // An invitation for one address does nothing for another, and ends in time.
  await rpc("invite", { station: b.id, email: viewer.email }, ben.token);
  assert.equal((await rpc("accept_invitations", {}, anna.token)).json, 0);
  sql(`update public.invitations set expires_at = private.now_s() - 1 where station_id = '${b.id}'`);
  assert.equal((await rpc("accept_invitations", {}, viewer.token)).json, 0);
  await rpc("invite", { station: b.id, email: viewer.email }, ben.token);
  assert.equal((await rpc("accept_invitations", {}, viewer.token)).json, 1);
});

test("a clip that breaks any rule is refused", async () => {
  const box = await home(anna);
  const heard = bird();
  refused(await box.clip(heard.id), 409, "sighting_first");
  await box.events([heard]);
  const data = chirp();
  const header = chirp();
  header[24] ^= 1;
  refused(await box.clip(heard.id, data.subarray(0, -2)), 400, "bad_request");
  refused(await box.clip(heard.id, Buffer.concat([data, Buffer.alloc(2)])), 413, "too_large");
  refused(await box.clip(heard.id, header), 400, "bad_request");
  refused(await box.clip(heard.id, data, digest(header)), 400, "bad_request");
  refused(await box.clip(heard.id, data, digest(data), "application/octet-stream"), 400, "bad_request");
  assert.equal((await box.consent(false)).status, 204);
  refused(await box.clip(heard.id), 403, "consent_needed");
  // A choice made after the sound was heard does not cover it.
  await box.consent(true, now());
  refused(await box.clip(heard.id), 404, "not_found");
  await box.consent(true);
  assert(!(await stored(box.id, heard.id)));
  assert.equal((await box.clip(heard.id)).status, 204);
  assert.equal((await box.clip(heard.id)).status, 204, "Sending it twice is safe");

  // Deleted by the owner: gone from every reply at once, and it stays gone.
  assert.equal((await rpc("delete_clip", { station: box.id, sighting: heard.id }, anna.token)).status, 204);
  assert.equal(await clipOf(box.id, anna, heard.id), "removed");
  assert.notEqual((await file(box.id, heard.id, anna.token)).status, 200);
  refused(await box.clip(heard.id), 404, "not_found");
  const second = await sing(box);
  assert.equal((await rpc("delete_sighting", { station: box.id, sighting: second }, anna.token)).status, 204);
  assert.equal(await clipOf(box.id, anna, second), undefined);
  assert.deepEqual((await box.events([bird(second)])).json, { ...example("events-reply"), accepted: [], rejected: [second] });
  refused(await box.clip(second), 404, "not_found");
  const third = await sing(box);
  assert.equal((await rpc("delete_clips", { station: box.id }, anna.token)).status, 204);
  assert.equal(await clipOf(box.id, anna, third), "removed");
  assert.equal((await cleanup()).status, 200);
  for (const id of [heard.id, second, third]) assert(!(await stored(box.id, id)), "A deleted file is still stored");

  // Deleting the station on the site ends sharing for the box.
  await pause(1100);
  const fourth = await sing(box, now()); // heard after all clips were deleted
  assert.equal((await rpc("delete_station", { station: box.id }, anna.token)).status, 204);
  refused(await box.events([bird()]), 410, "sharing_ended");
  assert.equal((await cleanup()).status, 200);
  assert(!(await stored(box.id, fourth)));
});

test("limits hold for each box, and the switches stop sharing", async () => {
  const box = await home(anna);
  const set = (change) => sql("update public.service set " + change);
  try {
    set("events_gap_s = 60");
    assert.equal((await box.events([bird()])).status, 200);
    const early = await box.events([bird()]);
    refused(early, 429, "slow_down");
    assert(early.json.error.retry_after_s >= 1);
    assert.equal((await b.events([])).status, 429, "Ben's box sent moments ago too");
    set("events_gap_s = 0, events_a_day = 2");
    assert.equal((await box.events([bird()])).status, 200);
    refused(await box.events([bird()]), 429, "daily_limit");
    set("events_a_day = 1000, sightings_a_day = 3");
    refused(await box.events([bird(), bird()]), 429, "daily_limit");
    set("sightings_a_day = 5000, clips_a_day = 1");
    await sing(box);
    const extra = bird();
    await box.events([extra]);
    refused(await box.clip(extra.id), 429, "daily_limit");
    set("clips_a_day = 60, clips_paused = true");
    refused(await box.clip(extra.id), 503, "clips_paused");
    assert.equal((await box.events([])).json.clips, "paused");
    set("clips_paused = false, paused = true");
    for (const reply of [box.events([]), box.clip(extra.id), box.consent(true), start()]) refused(await reply, 503, "unavailable");
    assert.equal((await rpc("feed", { station: box.id }, anna.token)).status, 200);
    set("paused = false, ended = true, notice = 'Closing soon'");
    refused(await box.events([]), 410, "sharing_ended");
    set("ended = false");
    assert.equal((await box.events([])).json.notice, "Closing soon");
    // A person can invite at most 20 others.
    sql(`insert into public.invitations (station_id, email) select '${box.id}', 'p' || n || '@example.com' from generate_series(1, 20) n`);
    refused(await rpc("invite", { station: box.id, email: "one-more@example.com" }, anna.token), 403, "too_many");
  } finally {
    set("paused = false, clips_paused = false, ended = false, notice = null, events_gap_s = 0, events_a_day = 1000, sightings_a_day = 5000, clips_a_day = 60");
  }
});

test("clips go after 7 days and sightings after 30, files included", async () => {
  const box = await home(anna);
  const [old, older, fresh] = [await sing(box), await sing(box), await sing(box)];
  // Moving the times back is the same as moving the clock on.
  sql(`update public.sightings set at = at - 7 * 86400 where id = '${old}'; update public.sightings set at = at - 30 * 86400 where id = '${older}'`);
  // Refused at once, even before the cleanup has run.
  assert.notEqual((await file(box.id, old, anna.token)).status, 200);
  assert(await stored(box.id, old));
  assert.equal((await cleanup("wrong")).status, 401);
  assert(await stored(box.id, old));
  assert.equal((await cleanup()).status, 200);
  assert.deepEqual([await stored(box.id, old), await stored(box.id, older), await stored(box.id, fresh)], [false, false, true]);
  assert.equal(sql(`select count(*) from public.sightings where id in ('${old}', '${older}')`), "1");
  assert.equal((await file(box.id, fresh, anna.token)).status, 200);
  // An upload that was cut off half way leaves nothing behind.
  const lost = newId();
  await http(`/storage/v1/object/clips/${box.id}/${lost}.wav`, { key: SECRET, body: chirp(), headers: { "Content-Type": "audio/wav" } });
  sql(`insert into public.trash values ('${box.id}/${lost}.wav', private.now_s() + 600)`);
  await cleanup();
  assert(await stored(box.id, lost), "Taken too early");
  sql("update public.trash set due_at = 0");
  await cleanup();
  assert(!(await stored(box.id, lost)));
});

test("a restored backup does not bring back what was deleted", async () => {
  const [box, whole] = [await home(anna), await home(anna)];
  const [clip, sighting, kept] = [await sing(box), await sing(box), await sing(box)];
  await sing(whole);
  const guest = address("guest");
  await rpc("invite", { station: box.id, email: guest }, anna.token);
  await rpc("invite", { station: box.id, email: viewer.email }, anna.token);
  assert.equal((await rpc("accept_invitations", {}, viewer.token)).json, 1);

  const tables = ["stations", "station_keys", "members", "invitations", "sightings", "clips", "consents", "refused"];
  sql(`create schema if not exists backup; ${tables.map((t) => `drop table if exists backup.${t}; create table backup.${t} as table public.${t};`).join(" ")}`);
  await rpc("delete_clip", { station: box.id, sighting: clip }, anna.token);
  await rpc("delete_sighting", { station: box.id, sighting }, anna.token);
  await rpc("remove_person", { station: box.id, email: viewer.email }, anna.token);
  await rpc("remove_person", { station: box.id, email: guest }, anna.token);
  await rpc("delete_station", { station: whole.id }, anna.token);
  assert.equal((await cleanup()).status, 200);
  assert.equal(sql("select count(*) from public.deletions"), "0", "Every deletion is copied out of the database");

  // Restore: the database returns to the old copy. Files are not part of it.
  // Triggers are off while rows are replaced, as they are for a real restore.
  sql(`begin; set local session_replication_role = replica;
    ${tables.map((t) => `delete from public.${t};`).join(" ")}
    ${tables.map((t) => `insert into public.${t} ${t === "consents" ? "overriding system value" : ""} select * from backup.${t};`).join(" ")} commit;`);
  assert.equal(await clipOf(box.id, anna, sighting), "ready", "The restore brought it back");
  assert.equal((await rpc("feed", { station: box.id }, viewer.token)).status, 200);
  assert.equal((await rpc("feed", { station: whole.id }, anna.token)).status, 200);

  const said = execFileSync("node", [cloud + "supabase/reapply.mjs"], { encoding: "utf8", env: { ...process.env, SERVICE_URL: URL_, SERVICE_KEY: SECRET } });
  assert.match(said, /Removed \d+ rows/);
  assert.equal(await clipOf(box.id, anna, sighting), undefined);
  assert.equal(await clipOf(box.id, anna, clip), "removed");
  assert.equal(await clipOf(box.id, anna, kept), "ready");
  refused(await rpc("feed", { station: box.id }, viewer.token), 404, "not_found");
  refused(await rpc("feed", { station: whole.id }, anna.token), 404, "not_found");
  assert(!(await rpc("people", { station: box.id }, anna.token)).json.some((p) => p.email === guest));
  refused(await box.clip(clip), 404, "not_found");
  assert.deepEqual((await box.events([bird(sighting)])).json.rejected, [sighting]);
  refused(await whole.events([]), 410, "sharing_ended");
  sql("drop schema backup cascade");
});
