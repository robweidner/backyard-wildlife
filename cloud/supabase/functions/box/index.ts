// Everything a station sends. Checks run from cheap to costly: size, type and
// key shape first, then the key itself, then every field, then the database.
import {
  checkClip,
  CLIP_BYTES,
  EVENTS_BYTES,
  helloProof,
  hex,
  isId,
  isSecret,
  readBody,
  readConsent,
  readEmpty,
  readEvents,
  readHello,
  readJson,
  readPoll,
  Refusal,
  refuse,
  secret,
  sha256,
  unhex,
} from "../_shared/protocol.ts";
import { call, ownHost, rpc, sender } from "../_shared/service.ts";

const SMALL = 2048;
const LETTERS = "BCDFGHJKLMNPQRSTVWXZ";
const bytea = (data: Uint8Array) => "\\x" + hex(data);
const done = () => new Response(null, { status: 204 });

async function json(request: Request, most = SMALL): Promise<unknown> {
  const type = request.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  const data = await readBody(request, most);
  if (data.length > 0 && type !== "application/json") throw new Refusal("bad_request");
  return readJson(data);
}

function userCode(): string {
  // Only bytes below 240 are used, so every letter is equally likely.
  let code = "";
  while (code.length < 8) {
    for (const byte of crypto.getRandomValues(new Uint8Array(16))) {
      if (byte < 240 && code.length < 8) code += LETTERS[byte % 20];
    }
  }
  return code;
}

async function answer(request: Request): Promise<Response> {
  const path = new URL(request.url).pathname.replace(/^.*?\/box(?=\/v1\/)/, "");
  const what = request.method + " " + path;

  if (what === "POST /v1/link/start") {
    readEmpty(await json(request));
    const device_code = secret();
    const code = userCode();
    await rpc("box_link_start", {
      device_hash: bytea(await sha256(device_code)),
      user_code: code,
      sender: await sender(request),
    });
    return Response.json({
      v: 1,
      device_code,
      user_code: code.slice(0, 4) + "-" + code.slice(4),
      verify_url: Deno.env.get("SHARING_SITE") ?? "http://127.0.0.1:8790/link",
      expires_s: 600,
      interval_s: 5,
    });
  }
  if (what === "POST /v1/link/poll") {
    const { device_code } = readPoll(await json(request));
    const station_id = hex(crypto.getRandomValues(new Uint8Array(16)));
    const station_key = secret();
    const reply = await rpc<{ status: string; account_hint?: string }>("box_link_poll", {
      device: bytea(await sha256(device_code)),
      new_id: station_id,
      new_hash: bytea(await sha256(station_key)),
    });
    return Response.json({ v: 1, ...reply, ...(reply.status === "approved" ? { station_id, station_key } : {}) });
  }
  if (what === "POST /v1/box/hello") {
    const { station_id, nonce } = readHello(await json(request));
    const host = ownHost();
    const hash = await rpc<string>("box_hash", { station: station_id });
    return Response.json({ v: 1, proof: await helloProof(unhex(hash), host, station_id, nonce) });
  }

  const clip = path.match(/^\/v1\/box\/clips\/([0-9a-f]{32})$/)?.[1];
  const known =
    ["POST /v1/box/confirm", "POST /v1/box/events", "POST /v1/box/consent", "DELETE /v1/box"].includes(what) ||
    (clip && request.method === "PUT");
  if (!known) throw new Refusal("not_found");

  const station = request.headers.get("x-station");
  const key = request.headers.get("authorization")?.match(/^Bearer (.+)$/)?.[1];
  if (!isId(station) || !isSecret(key)) throw new Refusal("bad_key");
  const who = { station, key_hash: bytea(await sha256(key!)) };

  if (clip) {
    if (request.headers.get("content-type")?.trim().toLowerCase() !== "audio/wav") throw new Refusal("bad_request");
    const data = await readBody(request, CLIP_BYTES);
    await checkClip(data, request.headers.get("x-content-sha256"));
    if (await rpc<boolean>("box_clip_start", { ...who, sighting: clip })) return done();
    const stored = await call(`/storage/v1/object/clips/${station}/${clip}.wav`, {
      method: "POST",
      headers: { "Content-Type": "audio/wav", "Cache-Control": "private, no-store", "x-upsert": "true" },
      body: data,
    });
    await stored.body?.cancel();
    if (!stored.ok) {
      console.error("Storing a clip failed: " + stored.status);
      throw new Refusal("unavailable");
    }
    await rpc("box_clip_done", { ...who, sighting: clip });
    return done();
  }
  switch (what) {
    case "POST /v1/box/confirm":
      readEmpty(await json(request));
      await rpc("box_confirm", who);
      return done();
    case "POST /v1/box/events":
      return Response.json(await rpc("box_events", { ...who, message: readEvents(await json(request, EVENTS_BYTES)) }));
    case "POST /v1/box/consent": {
      const { clips, text_version = null, at } = readConsent(await json(request), Date.now() / 1000);
      await rpc("box_consent", { ...who, clips, text_version, at });
      return done();
    }
    default:
      await rpc("box_erase", who);
      return done();
  }
}

Deno.serve(async (request) => {
  try {
    return await answer(request);
  } catch (error) {
    if (!(error instanceof Refusal)) console.error("Unexpected " + (error as Error)?.name);
    return refuse(error);
  }
});
