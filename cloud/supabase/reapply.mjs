// After restoring a database backup, deletes again what people had deleted.
//
//   1. Turn the service off:  update public.service set paused = true;
//   2. Restore the backup, then run step 1 again, because the backup undoes it.
//   3. SERVICE_URL=https://... SERVICE_KEY=sb_secret_... node cloud/supabase/reapply.mjs
//   4. Turn the service on:   update public.service set paused = false;
//
// Viewers can still look while the service is paused, so do step 3 at once.
// The records live in the private "deletions" bucket, outside the database backup.
const { SERVICE_URL, SERVICE_KEY } = process.env;
if (!SERVICE_URL || !SERVICE_KEY) {
  console.error("Set SERVICE_URL and SERVICE_KEY");
  process.exit(2);
}
async function call(path, body) {
  const response = await fetch(SERVICE_URL + path, {
    method: body ? "POST" : "GET",
    headers: {
      apikey: SERVICE_KEY,
      ...(SERVICE_KEY.startsWith("ey") ? { Authorization: "Bearer " + SERVICE_KEY } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error(`${path.split("?")[0]} answered ${response.status}`);
  return response.json();
}
const names = [];
for (let offset = 0; ; offset += 1000) {
  const page = await call("/storage/v1/object/list/deletions", {
    prefix: "",
    limit: 1000,
    offset,
    sortBy: { column: "name", order: "asc" },
  });
  names.push(...page.map((file) => file.name));
  if (page.length < 1000) break;
}
let items = 0;
let removed = 0;
for (const name of names) {
  const batch = await call("/storage/v1/object/authenticated/deletions/" + name);
  items += batch.length;
  removed += await call("/rest/v1/rpc/reapply", { items: batch });
}
console.log(`Read ${items} deletions from ${names.length} files. Removed ${removed} rows that had come back.`);
