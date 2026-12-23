// Removes what has expired and the files behind deleted clips, and copies the
// record of deletions to file storage. Runs every five minutes.
import { sha256, hex } from "../_shared/protocol.ts";
import { call, rpc } from "../_shared/service.ts";

const KEEP_RECORDS_S = 60 * 86400; // longer than any database backup is kept
const token = Deno.env.get("CLEANUP_TOKEN") ?? "";

async function files(method: string, path: string, body: unknown): Promise<Response> {
  const response = await call("/storage/v1/object" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error("storage " + response.status);
  return response;
}
async function rows<T>(path: string, init: RequestInit = {}): Promise<T[]> {
  const response = await call("/rest/v1/" + path, init);
  if (!response.ok) throw new Error("rows " + response.status);
  return response.status === 204 ? [] : await response.json();
}

async function clean() {
  const report = { records: 0, files: 0 };

  // The record goes first: a deletion must never depend on the database alone.
  for (;;) {
    const batch = await rows<{ n: number }>("deletions?select=*&order=n&limit=500");
    if (batch.length === 0) break;
    await (await files("POST", `/deletions/${Math.floor(Date.now() / 1000)}-${crypto.randomUUID()}.json`, batch)).body?.cancel();
    // Numbers are not handed out in commit order, so name each row that was saved.
    await rows(`deletions?n=in.(${batch.map((d) => d.n).join(",")})`, { method: "DELETE" });
    report.records += batch.length;
  }

  const now = await rpc<number>("sweep");
  for (;;) {
    const due = await rows<{ path: string }>(`trash?select=path&due_at=lte.${now}&order=path&limit=100`);
    if (due.length === 0) break;
    const paths = due.map((d) => d.path);
    await (await files("DELETE", "/clips", { prefixes: paths })).body?.cancel();
    const list = paths.map((path) => `"${path}"`).join(",");
    await rows(`trash?due_at=lte.${now}&path=in.(${encodeURIComponent(list)})`, { method: "DELETE" });
    report.files += paths.length;
  }

  const old = await (
    await files("POST", "/list/deletions", { prefix: "", limit: 1000, sortBy: { column: "name", order: "asc" } })
  ).json();
  const past = old.map((f: { name: string }) => f.name).filter((name: string) => parseInt(name) < now - KEEP_RECORDS_S);
  if (past.length) await (await files("DELETE", "/deletions", { prefixes: past })).body?.cancel();
  return report;
}

Deno.serve(async (request) => {
  const given = request.headers.get("x-cleanup-token") ?? "";
  // Comparing digests takes the same time however much of the token is right.
  if (token.length < 32 || hex(await sha256(given)) !== hex(await sha256(token))) {
    return new Response(null, { status: 401 });
  }
  try {
    return Response.json(await clean());
  } catch (error) {
    console.error("Cleanup stopped: " + (error as Error).message);
    return new Response(null, { status: 500 });
  }
});
