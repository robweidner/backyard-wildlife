-- Yard Chorus sharing service.
--
-- People read through row rules: a signed-in person sees a station only if they
-- own it or were invited. They never write to a table directly. Owner actions are
-- functions that check ownership first. Station requests come through the box
-- function, which holds the only key that can call the box_* functions here.
-- Times are whole seconds since 1970, as in docs/protocol.md.

create schema private;
revoke all on schema private from public;
grant usage on schema private to authenticated, service_role;
-- New functions and tables start closed. The lists at the end open them.
alter default privileges revoke execute on functions from public;
alter default privileges in schema public revoke execute on functions from anon, authenticated;
alter default privileges in schema public revoke all on tables from anon, authenticated;

create function private.now_s() returns bigint
language sql stable set search_path = '' as
$$ select floor(extract(epoch from pg_catalog.now()))::bigint $$;

---------------------------------------------------------------- tables

create table public.service (
  one boolean primary key default true check (one),
  paused boolean not null default false,
  clips_paused boolean not null default false,
  ended boolean not null default false,
  notice text check (char_length(notice) <= 500),
  events_gap_s integer not null default 60 check (events_gap_s between 0 and 3600),
  events_a_day integer not null default 1000,
  sightings_a_day integer not null default 5000,
  clips_a_day integer not null default 60,
  -- From one sender, when the hosting service says who sent a request.
  asks_an_hour integer not null default 20,
  links_an_hour integer not null default 10
);
insert into public.service default values;

create table public.approved_owners (
  email text primary key check (email = lower(email)),
  added_at timestamptz not null default now()
);

-- Birds whose place should not be shared. Provisional: the box leaves out the
-- same ten names, so change both lists together.
create table public.sensitive_species (species text primary key);
insert into public.sensitive_species values
  ('Centrocercus minimus'),
  ('Falco rusticolus'),
  ('Grus americana'),
  ('Gymnogyps californianus'),
  ('Leuconotopicus borealis'),
  ('Dryobates borealis'),
  ('Setophaga chrysoparia'),
  ('Strix nebulosa'),
  ('Strix occidentalis'),
  ('Vireo atricapilla');

create table public.stations (
  id text primary key check (id ~ '^[0-9a-f]{32}$'),
  owner uuid not null references auth.users (id) on delete cascade,
  name text not null default '' check (char_length(name) <= 80),
  state text not null default 'checking' check (state in ('listening', 'paused', 'checking')),
  last_heard bigint,
  last_contact bigint,
  app text not null default '',
  model text not null default '',
  created_at bigint not null default private.now_s(),
  confirmed_at bigint,
  -- "Delete all clips" covers sounds up to this time, also those still on the
  -- station or on their way.
  clips_deleted_before bigint not null default 0
);
create index on public.stations (owner);

-- No link to stations: a key outlives its station for a while, so that the
-- station hears "sharing_ended" and not only "bad_key".
create table public.station_keys (
  station_id text primary key,
  hash bytea not null check (octet_length(hash) = 32),
  ended_at bigint
);

create table public.links (
  device_hash bytea primary key,
  user_code text not null unique,
  status text not null default 'pending' check (status in ('pending', 'approved', 'denied')),
  answered_by uuid references auth.users (id) on delete cascade,
  expires_at bigint not null
);

create table public.members (
  station_id text not null references public.stations (id) on delete cascade,
  user_id uuid not null references auth.users (id) on delete cascade,
  since bigint not null default private.now_s(),
  primary key (station_id, user_id)
);
create index on public.members (user_id);

create table public.invitations (
  station_id text not null references public.stations (id) on delete cascade,
  email text not null check (email = lower(email) and char_length(email) <= 254),
  created_at bigint not null default private.now_s(),
  expires_at bigint not null default private.now_s() + 7 * 86400,
  primary key (station_id, email)
);
create index on public.invitations (email);

create table public.sightings (
  station_id text not null references public.stations (id) on delete cascade,
  id text not null check (id ~ '^[0-9a-f]{32}$'),
  at bigint not null,
  species text not null check (char_length(species) between 3 and 80),
  name text check (char_length(name) <= 80),
  primary key (station_id, id)
);
create index on public.sightings (station_id, at);
create index on public.sightings (at);

-- A row here means the clip can be played. The file is <station>/<id>.wav.
create table public.clips (
  station_id text not null,
  id text not null,
  stored_at bigint not null default private.now_s(),
  primary key (station_id, id),
  foreign key (station_id, id) references public.sightings (station_id, id) on delete cascade
);

create table public.consents (
  n bigint generated always as identity primary key,
  station_id text not null references public.stations (id) on delete cascade,
  clips boolean not null,
  text_version text,
  at bigint not null,
  received_at bigint not null default private.now_s()
);
create index on public.consents (station_id, n desc);

-- Deleted ids stay refused for 48 hours.
create table public.refused (
  station_id text not null references public.stations (id) on delete cascade,
  id text not null,
  what text not null check (what in ('sighting', 'clip')),
  at bigint not null default private.now_s(),
  primary key (station_id, id, what)
);

create table public.daily_counts (
  station_id text not null references public.stations (id) on delete cascade,
  day date not null default current_date,
  requests integer not null default 0,
  sightings integer not null default 0,
  clips integer not null default 0,
  last_events bigint not null default 0,
  primary key (station_id, day)
);

-- Files to delete through the storage service.
create table public.trash (
  path text primary key,
  due_at bigint not null default private.now_s()
);

-- Deletions waiting to be copied to file storage, outside the database backup.
create table public.deletions (
  n bigint generated always as identity primary key,
  what text not null check (what in ('station', 'sighting', 'clip', 'clips', 'member', 'invitation')),
  station_id text not null,
  item text,
  at bigint not null default private.now_s()
);

-- Requests of the last hour, to limit each sender. "who" is a keyed hash of a
-- network address. The key is a function secret and never in the database.
create table public.senders (
  n bigint generated always as identity primary key,
  what text not null check (what in ('code', 'link')),
  who bytea not null check (octet_length(who) = 32),
  at bigint not null default private.now_s()
);
create index on public.senders (what, who);
create index on public.senders (at);

-- When a sign-in code was last sent. Only for people who may sign in, and only
-- while that code works.
create table public.code_asks (
  email text primary key,
  at timestamptz not null default now()
);

alter table public.service enable row level security;
alter table public.senders enable row level security;
alter table public.code_asks enable row level security;
alter table public.approved_owners enable row level security;
alter table public.sensitive_species enable row level security;
alter table public.stations enable row level security;
alter table public.station_keys enable row level security;
alter table public.links enable row level security;
alter table public.members enable row level security;
alter table public.invitations enable row level security;
alter table public.sightings enable row level security;
alter table public.clips enable row level security;
alter table public.consents enable row level security;
alter table public.refused enable row level security;
alter table public.daily_counts enable row level security;
alter table public.trash enable row level security;
alter table public.deletions enable row level security;

revoke all on all tables in schema public from anon, authenticated;
grant select, insert, update, delete on all tables in schema public to service_role;

---------------------------------------------------------------- row rules

-- These two read past the row rules, so the rules can use them without looping.
create function private.owns(station text) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.stations s
    where s.id = station and s.owner = (select auth.uid())
  )
$$;
create function private.can_view(station text) returns boolean
language sql stable security definer set search_path = '' as $$
  select private.owns(station) or exists (
    select 1 from public.members m
    where m.station_id = station and m.user_id = (select auth.uid())
  )
$$;

-- Read only, and only what the feed needs. Tables not listed here stay closed.
grant select on public.stations, public.sightings, public.clips, public.consents, public.refused to authenticated;
create policy "Owners and viewers" on public.stations for select to authenticated using (private.can_view(id));
create policy "Owners and viewers" on public.sightings for select to authenticated using (private.can_view(station_id));
create policy "Owners and viewers" on public.clips for select to authenticated using (private.can_view(station_id));
create policy "Owners and viewers" on public.consents for select to authenticated using (private.can_view(station_id));
create policy "Owners and viewers" on public.refused for select to authenticated using (private.can_view(station_id));

---------------------------------------------------------------- files

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('clips', 'clips', false, 192044, array['audio/wav']),
  ('deletions', 'deletions', false, 1048576, array['application/json']);

-- Is this file a clip the signed-in person may play now?
create function private.can_play(path text) returns boolean
language sql stable set search_path = '' as $$
  select exists (
    select 1
    from public.clips c
    join public.sightings s on s.station_id = c.station_id and s.id = c.id
    where c.station_id = split_part(path, '/', 1)
      and path = c.station_id || '/' || c.id || '.wav'
      and s.at > private.now_s() - 7 * 86400
  )
$$;

-- Only a direct download with the person's own sign-in. Making a signed link
-- is a different operation, so it is refused.
create policy "Owners and viewers play clips" on storage.objects for select to authenticated
using (
  bucket_id = 'clips'
  and storage.operation() in ('storage.object.get_authenticated', 'object.get_authenticated')
  and private.can_play(name)
);

create function private.clip_gone() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.trash (path) values (old.station_id || '/' || old.id || '.wav')
  on conflict (path) do update set due_at = excluded.due_at;
  return null;
end $$;
create trigger clip_gone after delete on public.clips
for each row execute function private.clip_gone();

---------------------------------------------------------------- viewers

create function private.refuse(status integer, code text) returns void
language plpgsql set search_path = '' as
$$ begin raise exception using errcode = 'PT' || status, message = code; end $$;
create function private.must_own(station text) returns void
language plpgsql stable security definer set search_path = '' as $$
begin
  if not private.can_view(station) then perform private.refuse(404, 'not_found'); end if;
  if not private.owns(station) then perform private.refuse(403, 'not_allowed'); end if;
end $$;

-- Runs as the caller, so the row rules above decide what it can see.
create function public.feed(station text) returns jsonb
language plpgsql stable set search_path = '' as $$
declare
  s public.stations;
  now_s bigint := private.now_s();
begin
  select * into s from public.stations where id = station and confirmed_at is not null;
  if not found then perform private.refuse(404, 'not_found'); end if;
  return jsonb_build_object(
    'v', 1,
    'now', now_s,
    'station', jsonb_build_object(
      'name', s.name,
      'state', case when coalesce(s.last_contact, 0) < now_s - 1500 then 'offline' else s.state end,
      'last_heard', s.last_heard,
      'app', s.app,
      'model', s.model
    ),
    -- Clips shared earlier stay playable after the choice is turned off,
    -- until they expire or the owner deletes them.
    'clips_enabled',
      coalesce((select c.clips from public.consents c where c.station_id = station order by c.n desc limit 1), false)
      or exists (select 1 from public.clips c where c.station_id = station),
    'sightings', (
      select coalesce(jsonb_agg(
        jsonb_strip_nulls(jsonb_build_object(
          'id', x.id, 'at', x.at, 'species', x.species, 'name', x.name, 'clip', x.clip
        )) order by x.at, x.id), '[]'::jsonb)
      from (
        select g.*, case
          when exists (select 1 from public.clips c where c.station_id = station and c.id = g.id) then 'ready'
          when exists (select 1 from public.refused r where r.station_id = station and r.id = g.id and r.what = 'clip') then 'removed'
          else 'none' end as clip
        from public.sightings g
        where g.station_id = station and g.at > now_s - 86400
        order by g.at desc, g.id desc
        limit 150
      ) x
    )
  );
end $$;

create function public.my_stations() returns jsonb
language sql stable set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'station_id', id,
    'name', name,
    'role', case when owner = (select auth.uid()) then 'owner' else 'viewer' end
  ) order by created_at, id), '[]'::jsonb)
  from public.stations where confirmed_at is not null
$$;

-- An invitation works once, for the address the person signed in with.
create function public.accept_invitations() returns integer
language plpgsql security definer set search_path = '' as $$
declare
  me uuid := auth.uid();
  mine text;
  added integer;
begin
  select lower(email) into mine from auth.users where id = me and email_confirmed_at is not null;
  if mine is null then return 0; end if;
  with used as (
    delete from public.invitations where email = mine returning station_id, expires_at
  )
  insert into public.members (station_id, user_id)
  select u.station_id, me from used u
  join public.stations s on s.id = u.station_id and s.owner <> me
  where u.expires_at > private.now_s()
  on conflict do nothing;
  get diagnostics added = row_count;
  return added;
end $$;

---------------------------------------------------------------- owner actions
-- These read and write past the row rules, so each one checks ownership first.

create function public.people(station text) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
  perform private.must_own(station);
  return (
    select coalesce(jsonb_agg(jsonb_build_object('email', p.email, 'invited', p.invited) order by p.invited, p.email), '[]'::jsonb)
    from (
      select u.email::text as email, false as invited
      from public.members m join auth.users u on u.id = m.user_id where m.station_id = station
      union all
      select i.email, true from public.invitations i
      where i.station_id = station and i.expires_at > private.now_s()
    ) p
  );
end $$;

create function public.invite(station text, email text) returns void
language plpgsql security definer set search_path = '' as $$
declare address text := lower(trim(email));
begin
  perform private.must_own(station);
  if address is null or char_length(address) > 254 or address !~ '^[^[:space:][:cntrl:]@]+@[^[:space:][:cntrl:]@]+\.[^[:space:][:cntrl:]@]+$' then
    perform private.refuse(400, 'bad_request');
  end if;
  perform 1 from public.stations where id = station for update;
  if (select count(*) from public.members where station_id = station)
     + (select count(*) from public.invitations i where i.station_id = station and i.email <> address) >= 20 then
    perform private.refuse(403, 'too_many');
  end if;
  insert into public.invitations (station_id, email) values (station, address)
  on conflict on constraint invitations_pkey
  do update set created_at = private.now_s(), expires_at = private.now_s() + 7 * 86400;
end $$;

create function public.remove_person(station text, email text) returns void
language plpgsql security definer set search_path = '' as $$
declare address text := lower(trim(email));
begin
  perform private.must_own(station);
  with gone as (
    delete from public.members m using auth.users u
    where m.station_id = station and u.id = m.user_id and lower(u.email) = address
    returning m.user_id
  )
  insert into public.deletions (what, station_id, item) select 'member', station, user_id::text from gone;
  delete from public.invitations i where i.station_id = station and i.email = address;
  -- The record holds a digest, so file storage never holds an address.
  insert into public.deletions (what, station_id, item)
  values ('invitation', station, encode(sha256(convert_to(address, 'UTF8')), 'hex'));
end $$;

create function private.drop_clip(station text, sighting text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.refused (station_id, id, what) values (station, sighting, 'clip')
  on conflict (station_id, id, what) do update set at = excluded.at;
  delete from public.clips where station_id = station and id = sighting;
end $$;

create function public.delete_clip(station text, sighting text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform private.must_own(station);
  if not exists (select 1 from public.sightings where station_id = station and id = sighting) then
    perform private.refuse(404, 'not_found');
  end if;
  perform private.drop_clip(station, sighting);
  insert into public.deletions (what, station_id, item) values ('clip', station, sighting);
end $$;

create function public.delete_clips(station text) returns void
language plpgsql security definer set search_path = '' as $$
declare cut bigint;
begin
  perform private.must_own(station);
  -- First, and it waits for an upload that is being finished. A station's clock
  -- may be a little ahead, so a sound already listed counts too.
  update public.stations s set clips_deleted_before = greatest(
    s.clips_deleted_before, private.now_s(), (select max(g.at) from public.sightings g where g.station_id = s.id)
  ) where s.id = station returning s.clips_deleted_before into cut;
  perform private.drop_clip(station, c.id) from public.clips c where c.station_id = station;
  insert into public.deletions (what, station_id, at) values ('clips', station, cut);
end $$;

create function public.delete_sighting(station text, sighting text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform private.must_own(station);
  delete from public.sightings where station_id = station and id = sighting;
  if not found then perform private.refuse(404, 'not_found'); end if;
  insert into public.refused (station_id, id, what) values (station, sighting, 'sighting')
  on conflict (station_id, id, what) do update set at = excluded.at;
  insert into public.deletions (what, station_id, item) values ('sighting', station, sighting);
end $$;

create function private.drop_station(station text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  delete from public.stations where id = station;
  insert into public.deletions (what, station_id) values ('station', station);
end $$;

create function public.delete_station(station text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform private.must_own(station);
  update public.station_keys set ended_at = private.now_s() where station_id = station;
  perform private.drop_station(station);
end $$;

-- Only someone on the approved list can link a box to their account.
create function public.answer_link(code text, allow boolean) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if not exists (
    select 1 from auth.users u join public.approved_owners a on a.email = lower(u.email)
    where u.id = auth.uid() and u.email_confirmed_at is not null
  ) then perform private.refuse(403, 'not_allowed'); end if;
  if allow and (select count(*) from public.stations where owner = auth.uid()) >= 5 then
    perform private.refuse(403, 'too_many');
  end if;
  update public.links
  set status = case when allow then 'approved' else 'denied' end, answered_by = auth.uid()
  where user_code = code and status = 'pending' and expires_at > private.now_s();
  if not found then perform private.refuse(404, 'not_found'); end if;
end $$;

---------------------------------------------------------------- the box function
-- Called only with the service's own key. The box function has already checked
-- the shape of every field.

-- Refuses a sender who has asked too often in the last hour.
create function private.limit_sender(kind text, sender bytea, most integer) returns void
language plpgsql set search_path = '' as $$
begin
  if sender is null then return; end if;
  perform pg_advisory_xact_lock(hashtextextended(kind || encode(sender, 'hex'), 0));
  if (select count(*) from public.senders s
      where s.what = kind and s.who = sender and s.at > private.now_s() - 3600) >= most then
    perform private.refuse(429, 'slow_down');
  end if;
  insert into public.senders (what, who) values (kind, sender);
end $$;

create function public.count_ask(sender bytea) returns void
language sql set search_path = '' as
$$ select private.limit_sender('code', sender, (select asks_an_hour from public.service)) $$;

create function public.box_link_start(device_hash bytea, user_code text, sender bytea default null) returns void
language plpgsql set search_path = '' as $$
begin
  if (select ended from public.service) then perform private.refuse(410, 'sharing_ended'); end if;
  if (select paused from public.service) then perform private.refuse(503, 'unavailable'); end if;
  perform private.limit_sender('link', sender, (select links_an_hour from public.service));
  delete from public.links where expires_at <= private.now_s();
  -- Anyone can ask for a code, so the number waiting is limited.
  if (select count(*) from public.links) >= 200 then perform private.refuse(429, 'slow_down'); end if;
  insert into public.links (device_hash, user_code, expires_at) values (device_hash, user_code, private.now_s() + 600);
end $$;

-- Makes the station when the code was approved. The answer is given once.
create function public.box_link_poll(device bytea, new_id text, new_hash bytea) returns jsonb
language plpgsql set search_path = '' as $$
declare
  l public.links;
  address text;
begin
  select * into l from public.links where device_hash = device for update;
  if not found or l.expires_at <= private.now_s() then return jsonb_build_object('status', 'expired'); end if;
  if l.status = 'pending' then return jsonb_build_object('status', 'pending'); end if;
  delete from public.links where device_hash = device;
  if l.status = 'denied' then return jsonb_build_object('status', 'denied'); end if;
  insert into public.stations (id, owner) values (new_id, l.answered_by);
  insert into public.station_keys (station_id, hash) values (new_id, new_hash);
  address := private.address_of(l.answered_by);
  return jsonb_build_object('status', 'approved', 'account_hint', left(address, 1) || '…@' || split_part(address, '@', 2));
end $$;

create function private.address_of(person uuid) returns text
language sql stable security definer set search_path = '' as
$$ select email::text from auth.users where id = person $$;

create function public.box_hash(station text) returns text
language plpgsql stable set search_path = '' as $$
declare k public.station_keys;
begin
  if (select ended from public.service) then perform private.refuse(410, 'sharing_ended'); end if;
  select * into k from public.station_keys where station_id = station;
  if not found then perform private.refuse(401, 'bad_key'); end if;
  if k.ended_at is not null then perform private.refuse(410, 'sharing_ended'); end if;
  return encode(k.hash, 'hex');
end $$;

-- Checks the key, then locks the station so its requests run one at a time.
create function private.enter(station text, key_hash bytea, writing boolean) returns public.stations
language plpgsql set search_path = '' as $$
declare s public.stations;
begin
  if not exists (select 1 from public.station_keys where station_id = station and hash = key_hash) then
    perform private.refuse(401, 'bad_key');
  end if;
  perform public.box_hash(station);
  if writing and (select paused from public.service) then perform private.refuse(503, 'unavailable'); end if;
  select * into s from public.stations where id = station for update;
  if not found then perform private.refuse(410, 'sharing_ended'); end if;
  return s;
end $$;

create function public.box_confirm(station text, key_hash bytea) returns void
language plpgsql set search_path = '' as $$
begin
  perform private.enter(station, key_hash, true);
  update public.stations set confirmed_at = coalesce(confirmed_at, private.now_s()) where id = station;
end $$;

create function private.confirmed(station text, key_hash bytea) returns void
language plpgsql set search_path = '' as $$
begin
  if (private.enter(station, key_hash, true)).confirmed_at is null then
    perform private.refuse(403, 'unconfirmed');
  end if;
end $$;

create function public.box_events(station text, key_hash bytea, message jsonb) returns jsonb
language plpgsql set search_path = '' as $$
declare
  now_s bigint := private.now_s();
  rules public.service;
  used public.daily_counts;
  accepted jsonb;
  last_events bigint;
begin
  perform private.confirmed(station, key_hash);
  select * into rules from public.service;
  select max(d.last_events) into last_events from public.daily_counts d where d.station_id = station;
  if last_events > now_s - rules.events_gap_s then perform private.refuse(429, 'slow_down'); end if;
  insert into public.daily_counts as d (station_id, requests, sightings, last_events)
  values (station, 1, jsonb_array_length(message -> 'sightings'), now_s)
  on conflict (station_id, day) do update
  set requests = d.requests + 1, sightings = d.sightings + excluded.sightings, last_events = now_s
  returning * into used;
  if used.requests > rules.events_a_day or used.sightings > rules.sightings_a_day then
    perform private.refuse(429, 'daily_limit');
  end if;

  update public.stations set
    name = message #>> '{station,name}',
    state = message #>> '{station,state}',
    last_heard = (message #>> '{station,last_heard}')::bigint,
    app = message #>> '{station,app}',
    model = message #>> '{station,model}',
    last_contact = now_s
  where id = station;

  insert into public.sightings (station_id, id, at, species, name)
  select distinct on (g.id) station, g.id, g.at, g.species, g.name
  from jsonb_to_recordset(message -> 'sightings') as g (id text, at bigint, species text, name text)
  where g.at between now_s - 48 * 3600 and now_s + 120
    and not exists (select 1 from public.sensitive_species x where lower(x.species) = lower(g.species))
    and not exists (select 1 from public.refused r where r.station_id = station and r.id = g.id and r.what = 'sighting')
  on conflict (station_id, id) do nothing;

  -- A sighting sent twice counts as accepted both times.
  select coalesce(jsonb_agg(g.id order by g.n), '[]'::jsonb) into accepted
  from (
    select e.value ->> 'id' as id, min(e.ordinality) as n
    from jsonb_array_elements(message -> 'sightings') with ordinality e group by 1
  ) g
  where exists (select 1 from public.sightings x where x.station_id = station and x.id = g.id);

  return jsonb_strip_nulls(jsonb_build_object(
    'v', 1,
    'accepted', accepted,
    'rejected', (
      select coalesce(jsonb_agg(distinct e.value ->> 'id'), '[]'::jsonb)
      from jsonb_array_elements(message -> 'sightings') e
      where not accepted ? (e.value ->> 'id')
    ),
    'next_after_s', 120,
    'clips', case when rules.clips_paused then 'paused' else 'accepting' end,
    'notice', rules.notice
  ));
end $$;

create function public.box_consent(station text, key_hash bytea, clips boolean, text_version text, at bigint) returns void
language plpgsql set search_path = '' as $$
begin
  perform private.confirmed(station, key_hash);
  insert into public.consents (station_id, clips, text_version, at) values (station, clips, text_version, at);
  delete from public.consents c where c.station_id = station and c.n not in (
    select k.n from public.consents k where k.station_id = station order by k.n desc limit 100
  );
end $$;

-- Every rule a clip must meet, apart from the file itself.
create function private.clip_rules(station text, sighting text) returns boolean
language plpgsql set search_path = '' as $$
declare
  agreed public.consents;
  heard bigint;
begin
  if (select clips_paused from public.service) then perform private.refuse(503, 'clips_paused'); end if;
  select * into agreed from public.consents where station_id = station order by n desc limit 1;
  if not coalesce(agreed.clips, false) then perform private.refuse(403, 'consent_needed'); end if;
  if exists (select 1 from public.refused where station_id = station and id = sighting) then
    perform private.refuse(404, 'not_found');
  end if;
  select at into heard from public.sightings where station_id = station and id = sighting;
  if heard is null then perform private.refuse(409, 'sighting_first'); end if;
  -- Sound heard before the choice was made is not covered by it. Only this clip
  -- is refused, because "consent_needed" would make the box turn clips off.
  if heard < agreed.at then perform private.refuse(404, 'not_found'); end if;
  if heard <= (select clips_deleted_before from public.stations where id = station) then
    perform private.refuse(404, 'not_found');
  end if;
  if heard <= private.now_s() - 7 * 86400 then perform private.refuse(404, 'not_found'); end if;
  return exists (select 1 from public.clips where station_id = station and id = sighting);
end $$;

-- Before the file is stored. True means it is already there.
create function public.box_clip_start(station text, key_hash bytea, sighting text) returns boolean
language plpgsql set search_path = '' as $$
declare used integer;
begin
  perform private.confirmed(station, key_hash);
  if private.clip_rules(station, sighting) then return true; end if;
  insert into public.daily_counts as d (station_id, clips) values (station, 1)
  on conflict (station_id, day) do update set clips = d.clips + 1
  returning clips into used;
  if used > (select clips_a_day from public.service) then perform private.refuse(429, 'daily_limit'); end if;
  -- If the upload is cut off, the cleanup removes whatever was stored.
  insert into public.trash (path, due_at) values (station || '/' || sighting || '.wav', private.now_s() + 600)
  on conflict (path) do update set due_at = excluded.due_at;
  return false;
end $$;

-- After the file is stored. The rules are checked again, because the owner may
-- have deleted the clip or turned clips off in between.
create function public.box_clip_done(station text, key_hash bytea, sighting text) returns void
language plpgsql set search_path = '' as $$
begin
  perform private.confirmed(station, key_hash);
  if private.clip_rules(station, sighting) then return; end if;
  -- Without this row the cleanup may already have taken the file.
  delete from public.trash where path = station || '/' || sighting || '.wav' and due_at > private.now_s();
  if not found then perform private.refuse(503, 'unavailable'); end if;
  insert into public.clips (station_id, id) values (station, sighting);
end $$;

create function public.box_erase(station text, key_hash bytea) returns void
language plpgsql set search_path = '' as $$
begin
  perform private.enter(station, key_hash, false);
  delete from public.station_keys where station_id = station;
  perform private.drop_station(station);
end $$;

create function private.has_place(address text) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from auth.users u where lower(u.email) = lower(address) and (
      exists (select 1 from public.stations s where s.owner = u.id)
      or exists (select 1 from public.members m where m.user_id = u.id)
    )
  )
$$;

create function public.may_sign_in(address text) returns boolean
language sql stable set search_path = '' as $$
  select exists (select 1 from public.approved_owners where email = lower(address))
    or exists (select 1 from public.invitations where email = lower(address) and expires_at > private.now_s())
    or private.has_place(address)
$$;

-- May a code be sent now? Only one works at a time and a new one ends the old
-- one, so nobody gets a second while the first still works and is unused.
create function public.claim_code(address text) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  mine text := lower(address);
  signed timestamptz;
begin
  if not public.may_sign_in(mine) then return false; end if;
  select max(last_sign_in_at) into signed from auth.users where lower(email) = mine;
  insert into public.code_asks as c (email, at) values (mine, now())
  on conflict (email) do update set at = excluded.at
  where c.at <= now() - interval '10 minutes' or c.at < signed;
  if not found then return false; end if;
  -- The sign-in service has the same limit of its own ("max_frequency"), but
  -- does not see that the last code was used.
  update auth.users set recovery_sent_at = null
  where lower(email) = mine and recovery_sent_at <= last_sign_in_at;
  return true;
end $$;

create function public.release_code(address text) returns void
language sql set search_path = '' as
$$ delete from public.code_asks where email = lower(address) $$;

---------------------------------------------------------------- cleanup

-- Returns the database's time, so that the caller compares with the same clock.
create function public.sweep() returns bigint
language plpgsql set search_path = '' as $$
declare now_s bigint := private.now_s();
begin
  delete from public.clips c using public.sightings s
  where s.station_id = c.station_id and s.id = c.id and s.at <= now_s - 7 * 86400;
  delete from public.sightings where at <= now_s - 30 * 86400;
  delete from public.refused where at <= now_s - 48 * 3600;
  delete from public.invitations where expires_at <= now_s;
  delete from public.links where expires_at <= now_s;
  delete from public.senders where at <= now_s - 3600;
  delete from public.code_asks where at <= now() - interval '10 minutes';
  delete from public.stations where confirmed_at is null and created_at <= now_s - 86400;
  delete from public.station_keys k where k.ended_at <= now_s - 14 * 86400
    or (k.ended_at is null and not exists (select 1 from public.stations s where s.id = k.station_id));
  delete from public.daily_counts where day < current_date - 40;
  return now_s;
end $$;

-- After a restore: applies the deletions that were kept in file storage.
create function public.reapply(items jsonb) returns integer
language plpgsql set search_path = '' as $$
declare
  d record;
  total integer := 0;
  changed integer;
begin
  for d in select * from jsonb_to_recordset(items) as x (what text, station_id text, item text, at bigint) order by x.at loop
    case d.what
      when 'station' then
        update public.station_keys set ended_at = d.at where station_id = d.station_id;
        delete from public.stations where id = d.station_id;
      when 'sighting' then
        delete from public.sightings where station_id = d.station_id and id = d.item;
      when 'clip' then
        delete from public.clips where station_id = d.station_id and id = d.item;
      when 'clips' then
        update public.stations set clips_deleted_before = greatest(clips_deleted_before, d.at) where id = d.station_id;
        delete from public.clips where station_id = d.station_id and stored_at <= d.at;
      when 'member' then
        delete from public.members where station_id = d.station_id and user_id = d.item::uuid and since <= d.at;
      when 'invitation' then
        delete from public.invitations where station_id = d.station_id and created_at <= d.at
          and encode(sha256(convert_to(email, 'UTF8')), 'hex') = d.item;
    end case;
    get diagnostics changed = row_count;
    total := total + changed;
    if d.what in ('sighting', 'clip') and d.at > private.now_s() - 48 * 3600 then
      insert into public.refused (station_id, id, what, at)
      select d.station_id, d.item, d.what, d.at
      where exists (select 1 from public.stations where id = d.station_id)
      on conflict do nothing;
    end if;
  end loop;
  return total;
end $$;

---------------------------------------------------------------- who may call what

revoke execute on all functions in schema public, private from public, anon, authenticated;
grant execute on function private.now_s(), private.refuse(integer, text) to authenticated, service_role;
grant execute on function private.owns(text), private.can_view(text), private.can_play(text) to authenticated;

grant execute on function public.feed(text), public.my_stations(), public.accept_invitations(),
  public.people(text), public.invite(text, text), public.remove_person(text, text),
  public.delete_clip(text, text), public.delete_clips(text), public.delete_sighting(text, text),
  public.delete_station(text), public.answer_link(text, boolean) to authenticated;
grant execute on function public.box_link_start(bytea, text, bytea), public.box_link_poll(bytea, text, bytea),
  public.box_hash(text), public.box_confirm(text, bytea), public.box_events(text, bytea, jsonb),
  public.box_consent(text, bytea, boolean, text, bigint), public.box_clip_start(text, bytea, text),
  public.box_clip_done(text, bytea, text), public.box_erase(text, bytea), public.may_sign_in(text),
  public.claim_code(text), public.release_code(text), public.count_ask(bytea),
  public.sweep(), public.reapply(jsonb) to service_role;
grant execute on function private.enter(text, bytea, boolean), private.confirmed(text, bytea),
  private.clip_rules(text, text), private.drop_station(text), private.has_place(text),
  private.address_of(uuid), private.limit_sender(text, bytea, integer) to service_role;

---------------------------------------------------------------- schedule

-- Every five minutes, so files are gone well within the promised hour.
-- It does nothing until the address and a token are stored in the vault.
-- The token can only start a cleanup. It is not the service's own key.
create extension if not exists pg_cron;
create extension if not exists pg_net with schema extensions;
select cron.schedule('yard-chorus-cleanup', '*/5 * * * *', $$
  select net.http_post(
    url := u.decrypted_secret || '/functions/v1/cleanup',
    headers := jsonb_build_object('Content-Type', 'application/json', 'X-Cleanup-Token', t.decrypted_secret),
    body := '{}'::jsonb
  )
  from vault.decrypted_secrets u, vault.decrypted_secrets t
  where u.name = 'project_url' and t.name = 'cleanup_token'
$$);
