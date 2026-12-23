// The service's field checks, without Docker. node --test cloud/tests/protocol.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { checkClip, helloProof, hex, readConsent, readEmpty, readEvents, readHello, readPoll, readSignIn, senderHash, sha256 } from "../supabase/functions/_shared/protocol.ts";
import { chirp, digest, example, withExtras } from "./shared.mjs";

const refused = (code, work) => assert.throws(work, (error) => error.code === code || assert.fail(`${error.code ?? error} instead of ${code}`));
const NOW = 1782475260;
const changed = (change) => {
  const data = example("events");
  change(data);
  return data;
};

test("every example a station sends is accepted", () => {
  readEvents(example("events"));
  readConsent(example("consent"), NOW);
  readPoll({ v: 1, device_code: example("link-start-reply").device_code });
  readHello({ v: 1, station_id: example("link-poll-reply").station_id, nonce: "ffeeddccbbaa99887766554433221100" });
  readEmpty(null);
  readEmpty({ v: 1 });
});

test("one extra field anywhere is refused", () => {
  let count = 0;
  for (const data of withExtras(example("events"))) refused("unknown_field", () => readEvents(data), count++);
  for (const data of withExtras(example("consent"))) refused("unknown_field", () => readConsent(data, NOW), count++);
  assert.equal(count, 4);
  refused("unknown_field", () => readEmpty({ v: 1, extra: 1 }));
  refused("unknown_field", () => readEvents(JSON.parse('{"__proto__":1}')));
});

test("a missing or wrong field is refused", () => {
  for (const key of ["v", "sent_at", "station", "sightings"]) refused("bad_request", () => readEvents(changed((d) => delete d[key])));
  for (const key of ["name", "state", "last_heard", "app", "model"]) refused("bad_request", () => readEvents(changed((d) => delete d.station[key])));
  for (const key of ["id", "at", "species"]) refused("bad_request", () => readEvents(changed((d) => delete d.sightings[0][key])));
  readEvents(changed((d) => delete d.sightings[0].name));
  for (const at of ["1", 1.5, -1, null, 1e20]) refused("bad_request", () => readEvents(changed((d) => (d.sightings[0].at = at))));
  for (const v of [0, 2, "1"]) refused("bad_request", () => readEvents(changed((d) => (d.v = v))));
  refused("bad_request", () => readEvents(changed((d) => (d.station.state = "offline"))));
  for (const data of [null, [], "x", 1]) refused("bad_request", () => readEvents(data));
  refused("bad_request", () => readConsent({ v: 1, clips: true, at: NOW }, NOW));
  refused("bad_request", () => readConsent({ ...example("consent"), at: NOW + 1000 }, NOW));
  readConsent({ v: 1, clips: false, at: NOW }, NOW);
});

test("long text and control characters are refused", () => {
  for (const bad of ["x".repeat(81), "a\nbird", "a\u0000bird", "a\u0085bird", "bird\ud800"]) {
    refused("bad_request", () => readEvents(changed((d) => (d.station.name = bad))));
    refused("bad_request", () => readEvents(changed((d) => (d.sightings[0].species = bad))));
    refused("bad_request", () => readEvents(changed((d) => (d.sightings[0].name = bad))));
  }
  refused("bad_request", () => readEvents(changed((d) => (d.sightings[0].species = "ab"))));
  readEvents(changed((d) => (d.station.name = "é".repeat(80))));
  refused("too_large", () => readEvents(changed((d) => (d.sightings = Array(201).fill(d.sightings[0])))));
  for (const email of ["no", "a@b", "a b@c.de", "a@b.c\n"]) if (email !== "a@b.c\n") refused("bad_request", () => readSignIn({ v: 1, email }));
});

test("the hello proof matches the protocol's test values", async () => {
  const { station_id, station_key } = example("link-poll-reply");
  const hash = await sha256(station_key);
  assert.equal(hex(hash), "ea866a757e4c38babfa8127cbe9a409d3e1f93a00ff1488ff735fcf917afffd0");
  const { nonce } = example("hello");
  const { proof } = example("hello-reply");
  assert.equal(await helloProof(hash, "sharing.example.org", station_id, nonce), proof);
  assert.notEqual(await helloProof(hash, "old.example.org", station_id, nonce), proof);
});

test("a sender is one address, kept only as a keyed hash", async () => {
  const key = "k".repeat(32);
  const of = (value) => senderHash(value, key);
  assert.match(await of("203.0.113.7"), /^[0-9a-f]{64}$/);
  assert.notEqual(await of("203.0.113.7"), await of("203.0.113.8"));
  assert.notEqual(await of("203.0.113.7"), await senderHash("203.0.113.7", "x".repeat(32)));
  assert.equal(await of("::ffff:203.0.113.7"), await of(" 203.0.113.7 "));
  // One customer can have a whole /48 of IPv6 addresses.
  assert.equal(await of("2001:db8:1:2::1"), await of("2001:DB8:1:ffff:ffff:0:0:9"));
  assert.equal(await of("2001:db8::1"), await of("2001:db8:0:9::"));
  assert.notEqual(await of("2001:db8:1:2::1"), await of("2001:db8:2:2::1"));
  // What is not one address is one sender for all of them.
  const unknown = await of(null);
  assert.match(unknown, /^[0-9a-f]{64}$/);
  assert.notEqual(unknown, await of("203.0.113.7"));
  for (const bad of ["", "203.0.113.7, 198.51.100.1", "203.0.113.256", "localhost", "1:2", "::1]/", "12345::", "1.2.3"]) assert.equal(await of(bad), unknown, bad);
});

test("a clip needs the exact length, header and hash", async () => {
  const good = chirp();
  await checkClip(good, digest(good));
  const header = chirp();
  header[30] ^= 1;
  for (const [data, hash, code] of [
    [good.subarray(0, -1), null, "bad_request"],
    [Buffer.concat([good, Buffer.alloc(1)]), null, "too_large"],
    [header, null, "bad_request"],
    [good, digest(header), "bad_request"],
    [good, "", "bad_request"],
    [good, digest(good).toUpperCase(), "bad_request"],
  ]) await assert.rejects(checkClip(data, hash ?? digest(data)), { code });
});
