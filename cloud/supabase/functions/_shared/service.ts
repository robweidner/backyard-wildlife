// Calls to the database and file storage with the service's own key.
// The key stays here. It is never sent to a station or a page.
import { Refusal, STATUS } from "./protocol.ts";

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
