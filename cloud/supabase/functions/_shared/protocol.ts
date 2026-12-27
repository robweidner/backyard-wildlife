// The shape of everything a station may send, from docs/protocol.md.
// Nothing here talks to the network, so the tests can use it alone.

export const CLIP_BYTES = 192044;
export const EVENTS_BYTES = 65536;
export const CLIP_HEADER =
  "5249464624ee020057415645666d74201000000001000100007d000000fa0000020010006461746100ee0200";

export const STATUS: Record<string, number> = {
  bad_request: 400,
  unknown_field: 400,
  bad_key: 401,
  not_allowed: 403,
  consent_needed: 403,
  unconfirmed: 403,
  not_found: 404,
  sighting_first: 409,
  sharing_ended: 410,
  too_large: 413,
  update_needed: 426,
  slow_down: 429,
  daily_limit: 429,
  unavailable: 503,
  clips_paused: 503,
};

export class Refusal extends Error {
  code: string;
  wait?: number;
  constructor(code: string, wait?: number) {
    super(code);
    this.code = code;
    this.wait = wait;
  }
}

type Check = (value: unknown) => boolean;
type Shape = Record<string, Check | { optional: Check }>;

const whole: Check = (x) => Number.isSafeInteger(x) && (x as number) >= 0;
const text =
  (least: number, most: number): Check =>
  (x) => {
    if (typeof x !== "string" || /[\p{Cc}\p{Cs}\u2028\u2029]/u.test(x)) return false;
    const length = [...x].length;
    return length >= least && length <= most;
  };
const oneOf =
  (...values: unknown[]): Check =>
  (x) => values.includes(x);
export const isId: Check = (x) => typeof x === "string" && /^[0-9a-f]{32}$/.test(x);
/** 32 random bytes, written in base64 for addresses without padding. */
export const isSecret: Check = (x) => typeof x === "string" && /^[A-Za-z0-9_-]{43}$/.test(x);

function match(value: unknown, shape: Shape): void {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Refusal("bad_request");
  const given = value as Record<string, unknown>;
  // Checked first, so a new field is never mistaken for a wrong one.
  for (const key of Object.keys(given)) if (!Object.hasOwn(shape, key)) throw new Refusal("unknown_field");
  for (const [key, rule] of Object.entries(shape)) {
    const check = typeof rule === "function" ? rule : rule.optional;
    if (Object.hasOwn(given, key) ? !check(given[key]) : rule === check) throw new Refusal("bad_request");
  }
}

const one = oneOf(1);
const STATION: Shape = {
  name: text(1, 80),
  state: oneOf("listening", "paused", "checking"),
  last_heard: (x) => x === null || whole(x),
  app: text(1, 40),
  model: text(1, 80),
};
const SIGHTING: Shape = {
  id: isId,
  at: whole,
  species: text(3, 80),
  name: { optional: text(0, 80) },
};

export type Events = { v: 1; sent_at: number; station: Record<string, unknown>; sightings: Record<string, unknown>[] };
export type Consent = { v: 1; clips: boolean; text_version?: string | null; at: number };

export function readEvents(data: unknown): Events {
  match(data, { v: one, sent_at: whole, station: () => true, sightings: Array.isArray });
  const events = data as Events;
  match(events.station, STATION);
  if (events.sightings.length > 200) throw new Refusal("too_large");
  for (const sighting of events.sightings) match(sighting, SIGHTING);
  return events;
}

export function readConsent(data: unknown, now: number): Consent {
  match(data, {
    v: one,
    clips: oneOf(true, false),
    text_version: { optional: (x) => x === null || text(1, 40)(x) },
    at: whole,
  });
  const consent = data as Consent;
  if (consent.clips && !consent.text_version) throw new Refusal("bad_request");
  if (consent.at > now + 120) throw new Refusal("bad_request");
  return consent;
}

/** Requests whose body the protocol does not describe: nothing, or only "v". */
export function readEmpty(data: unknown): void {
  if (data !== null) match(data, { v: one });
}
export function readPoll(data: unknown): { device_code: string } {
  match(data, { v: one, device_code: isSecret });
  return data as { device_code: string };
}
export function readHello(data: unknown): { station_id: string; nonce: string } {
  match(data, { v: one, station_id: isId, nonce: isId });
  return data as { station_id: string; nonce: string };
}
export function readSignIn(data: unknown): string {
  match(data, { v: one, email: text(3, 254) });
  const email = (data as { email: string }).email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new Refusal("bad_request");
  return email;
}

export const hex = (data: ArrayBuffer | Uint8Array): string =>
  Array.from(new Uint8Array(data), (b) => b.toString(16).padStart(2, "0")).join("");
export const unhex = (value: string): Uint8Array<ArrayBuffer> =>
  Uint8Array.from(value.match(/../g) ?? [], (pair) => parseInt(pair, 16));
export const sha256 = async (data: string | Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> =>
  new Uint8Array(await crypto.subtle.digest("SHA-256", typeof data === "string" ? new TextEncoder().encode(data) : data));
export const secret = (): string =>
  btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replaceAll("=", "");

async function hmac(key: Uint8Array<ArrayBuffer>, message: string): Promise<string> {
  const made = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", made, new TextEncoder().encode(message)));
}

/**
 * Shows the station that this service holds the hash of its key. The host is this
 * service's own, so a proof passed on by another address does not fit there.
 */
export const helloProof = (keyHash: Uint8Array<ArrayBuffer>, host: string, station: string, nonce: string): Promise<string> =>
  hmac(keyHash, ["yc-cloud-1", host, station, nonce].join("\n"));

/** One IPv4 address, or the /48 network of an IPv6 address. Null for anything else. */
function network(value: string): string | null {
  const four = (x: string) => /^\d{1,3}(\.\d{1,3}){3}$/.test(x) && x.split(".").every((n) => Number(n) < 256);
  if (four(value)) return value;
  const mapped = value.match(/^::ffff:([\d.]+)$/)?.[1];
  if (mapped) return four(mapped) ? mapped : null;
  if (!/^[0-9a-f:]{2,39}$/.test(value) || !URL.canParse(`http://[${value}]/`)) return null;
  const [head, tail] = new URL(`http://[${value}]/`).hostname.slice(1, -1).split("::");
  const [first, last] = [head, tail ?? ""].map((part) => (part ? part.split(":") : []));
  const zeros = Array(8 - first.length - last.length).fill("0");
  return [...first, ...zeros, ...last].slice(0, 3).join(":") + "/48";
}

/**
 * A keyed hash of a sender's address, so that the address itself is never kept.
 * Everything that is not one address counts as one sender, so a wrong setting
 * makes the limits tighter and never takes them away.
 */
export const senderHash = (address: string | null, key: string): Promise<string> =>
  hmac(new TextEncoder().encode(key), network((address ?? "").trim().toLowerCase()) ?? "unknown");

/** Exact length, the one allowed header, and the hash the station promised. */
export async function checkClip(data: Uint8Array<ArrayBuffer>, promised: string | null): Promise<void> {
  if (data.length > CLIP_BYTES) throw new Refusal("too_large");
  if (data.length !== CLIP_BYTES || hex(data.subarray(0, 44)) !== CLIP_HEADER) throw new Refusal("bad_request");
  if (!/^[0-9a-f]{64}$/.test(promised ?? "") || hex(await sha256(data)) !== promised) throw new Refusal("bad_request");
}

/** Reads a body, but stops as soon as it is larger than allowed. */
export async function readBody(request: Request, most: number): Promise<Uint8Array<ArrayBuffer>> {
  if (Number(request.headers.get("content-length") ?? 0) > most) throw new Refusal("too_large");
  const data = new Uint8Array(most);
  let length = 0;
  for await (const part of request.body ?? []) {
    if (length + part.length > most) throw new Refusal("too_large");
    data.set(part, length);
    length += part.length;
  }
  return data.slice(0, length);
}
export function readJson(data: Uint8Array): unknown {
  if (data.length === 0) return null;
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(data));
  } catch {
    throw new Refusal("bad_request");
  }
}

export function refuse(error: unknown, headers: Record<string, string> = {}): Response {
  const known = error instanceof Refusal && Object.hasOwn(STATUS, error.code);
  const code = known ? error.code : "unavailable";
  const detail: Record<string, unknown> = { code };
  if (STATUS[code] === 429 || STATUS[code] === 503) {
    detail.retry_after_s = Math.min(86400, Math.max(1, (known && (error as Refusal).wait) || 300));
  }
  return Response.json({ v: 1, error: detail }, { status: STATUS[code], headers });
}
