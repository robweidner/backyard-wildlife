// Calls to the database and file storage with the service's own key.
// The key stays here. It is never sent to a station or a page.
import { Refusal, senderHash, STATUS } from "./protocol.ts";

const address = Deno.env.get("SUPABASE_URL")!;
const key: string = (() => {
  const named = Deno.env.get("SUPABASE_SECRET_KEYS");
  if (named) {
    const found = JSON.parse(named).default;
    if (found) return found;
  }
  return Deno.env.get("SUPABASE_SECRET_KEY") ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
})();

export function call(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("apikey", key);
  // Older keys are signed tokens and are also sent the older way.
  if (key.startsWith("ey")) headers.set("Authorization", "Bearer " + key);
  return fetch(address + path, { ...init, headers });
}

export async function rpc<T = null>(name: string, args: Record<string, unknown> = {}): Promise<T> {
  const response = await call("/rest/v1/rpc/" + name, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(args),
  });
  const reply = await response.json().catch(() => null);
  if (response.ok) return reply as T;
  const code = String(reply?.message);
  if (String(reply?.code).startsWith("PT") && Object.hasOwn(STATUS, code)) {
    const now = Date.now() / 1000;
    throw new Refusal(code, code === "daily_limit" ? Math.ceil(86400 - (now % 86400)) : code === "slow_down" ? 60 : 300);
  }
  // The database's own words could hold sent values, so only its code is logged.
  console.error(`${name} failed: ${response.status} ${String(reply?.code).slice(0, 10)}`);
  throw new Refusal("unavailable");
}

/** This service's public host, only from its own settings and never from a request. */
export function ownHost(): string {
  const host = Deno.env.get("SERVICE_HOST") ?? "";
  if (/^[a-z0-9.-]+(:\d+)?$/.test(host)) return host;
  console.error("SERVICE_HOST is not set");
  throw new Refusal("unavailable");
}

/**
 * Who sent this, as a keyed hash for the database, or null if that is unknown.
 * SENDER_HEADER names the header that the hosting service itself writes over. Any
 * other header could be made up by the sender, so none is read without it.
 */
export async function sender(request: Request): Promise<string | null> {
  const header = Deno.env.get("SENDER_HEADER");
  if (!header) return null;
  const secret = Deno.env.get("HASH_KEY") ?? "";
  if (secret.length < 32) {
    console.error("HASH_KEY is not set");
    throw new Refusal("unavailable");
  }
  const hash = await senderHash(request.headers.get(header), secret);
  if (!hash) console.error("No usable address in SENDER_HEADER");
  return hash && "\\x" + hash;
}
