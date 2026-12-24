# Sharing service

The cloud side of [the station protocol](../../docs/protocol.md). It is a draft and is not running anywhere.

| Part | What it does |
| --- | --- |
| `migrations/` | Tables, row rules, owner actions and the cleanup schedule |
| `functions/box` | Everything a station sends |
| `functions/sign-in` | Emails a code to approved and invited people. Gives everyone the same answer. |
| `functions/cleanup` | Removes expired rows and files, and copies the record of deletions to file storage |
| `reapply.mjs` | After a database restore, deletes again what people had deleted |

## Try it on this computer

You need Docker, the Supabase command-line tool, `psql` and Node 22.18 or newer. It uses ports 55421 and up.

```sh
node --test cloud/tests/protocol.test.mjs cloud/tests/functions.test.mjs   # no Docker needed
cloud/tests/local.sh start
cloud/tests/local.sh test
node cloud/tests/site.mjs                   # also needs @playwright/test
cloud/tests/local.sh stop
```

`stop` deletes this project's local data. Every home, person and sound in the checks is made up.

## Settings for a real project

- Add owners with `insert into public.approved_owners (email) values ('…');`. Only they can link a box.
- Set the function secrets `CLEANUP_TOKEN` (32 random characters or more) and `SHARING_SITE` (the address of the link page).
- Set `SERVICE_HOST` to the host in the address stations use, in lowercase and without `https://`. Without it no station can check the service, so none sends anything.
- Set `HASH_KEY` (32 random characters or more) and `SENDER_HEADER` to limit how often one sender can ask for sign-in and link codes. `SENDER_HEADER` must name a header that the hosting service itself writes over on every request. Send a false value to confirm that before you trust it. The right name for a hosted project has not been checked yet. Requests without a single valid address in that header share one limit, so a wrong name closes sign-in and linking early for everyone. Without `SENDER_HEADER` there is no limit per sender, only the limits for everyone together.
- Keep `max_frequency` for emails as long as `otp_expiry` when you copy the sign-in settings.
- Store `project_url` and the same `cleanup_token` in the database vault. Until then the scheduled cleanup does nothing, so nothing expires and deleted files stay in storage.
- `public.service` holds the pause switches, the limits and the notice shown to stations.
