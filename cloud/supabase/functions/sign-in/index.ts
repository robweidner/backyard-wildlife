// Emails a sign-in code to people who may use the site. Everyone gets the same
// answer at the same moment, so it does not tell who has an account. The limit per
// sender is checked before the address is looked at, for the same reason.
import { readBody, readJson, readSignIn, refuse } from "../_shared/protocol.ts";
import { call, rpc, sender } from "../_shared/service.ts";

declare const EdgeRuntime: { waitUntil(work: Promise<unknown>): void };

// Any page may ask, because no cookie or key of the visitor is used here.
const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "apikey, authorization, content-type",
  "Access-Control-Allow-Methods": "POST",
};

async function post(path: string, body: unknown): Promise<number> {
  const response = await call(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  await response.body?.cancel();
  return response.status;
}

async function send(email: string): Promise<void> {
  try {
    if (!(await rpc<boolean>("claim_code", { address: email }))) return;
    try {
      // 422 means the account is already there.
      const made = await post("/auth/v1/admin/users", { email, email_confirm: true });
      const sent = await post("/auth/v1/otp", { email, create_user: false });
      if (sent < 300) return;
      console.error(`Sign-in code not sent: ${made} ${sent}`);
    } catch {
      console.error("Sign-in code perhaps not sent");
    }
    // The next request may try again. If a code did go out, the sign-in service
    // itself still refuses to replace it while it works.
    await rpc("release_code", { address: email });
  } catch {
    console.error("Sign-in code not sent");
  }
}

Deno.serve(async (request) => {
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  try {
    if (request.method !== "POST") return new Response(null, { status: 405, headers: cors });
    const email = readSignIn(readJson(await readBody(request, 1024)));
    const from = await sender(request);
    if (from) await rpc("count_ask", { sender: from });
    EdgeRuntime.waitUntil(send(email));
    return Response.json({ v: 1 }, { headers: cors });
  } catch (error) {
    return refuse(error, cors);
  }
});
