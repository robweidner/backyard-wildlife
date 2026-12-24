# Station protocol, version 1 (draft)

This page says exactly what a station serves to screens on the home network and what it sends to a cloud service. It is a draft. No released version implements it yet.

The words **must** and **must not** are requirements. JSON blocks marked `example` are test fixtures: both sides must accept them as written.

## Principles

1. Birds are identified on the station. The cloud never receives continuous or live sound.
2. The station starts every cloud connection. A cloud reply can slow or stop sharing. It cannot start the microphone, turn anything on, change a setting or install software.
3. Home viewing works with no internet and no account.
4. Cloud sharing is off until the owner turns it on. Sound clips are a second choice inside it, also off.
5. There are no public pages. Every viewer is paired or invited.
6. Bird names are predictions, not confirmed observations. Every screen says so.

## Parts

| Part | What it is |
| --- | --- |
| **Station** | The box with the microphone |
| **Home door** | A small web server on the station for devices on the same network |
| **Card code** | A secret that comes with the station. It proves that someone has the station's card. |
| **Pass** | A secret that one paired device holds |
| **Cloud** | The sharing service |
| **Station key** | A secret the station uses to send to the cloud |

## Shared data

### Values

- Times are whole seconds since 1970, UTC.
- `id` is 32 lowercase hexadecimal characters. The station makes it as the first 32 hexadecimal characters of HMAC-SHA256 over `at`, a newline and the scientific name, with a random secret kept on the station. The same sighting always gets the same `id`, so sending it twice is safe.
- `species` is a scientific name, 3 to 80 characters. `name` is an optional common name, up to 80 characters.
- Text is UTF-8 without control characters. Screens must show it as text and never as HTML.

### Feed

A screen gets the same feed from the home door and from the cloud.

<!-- example: feed -->
```json
{
  "v": 1,
  "now": 1782475260,
  "station": {
    "name": "Garden",
    "state": "listening",
    "last_heard": 1782475258,
    "app": "0.3.0",
    "model": "birdnet-plus-3.0.1"
  },
  "clips_enabled": true,
  "sightings": [
    {
      "id": "778f369fe3f5858820b87eecc0edb92e",
      "at": 1782475200,
      "species": "Cardinalis cardinalis",
      "name": "Northern Cardinal",
      "clip": "ready"
    },
    {
      "id": "0b7d6a0f4e1c4a5f9d2e8c3b6a5f4e1d",
      "at": 1782475230,
      "species": "Thryothorus ludovicianus",
      "name": "Carolina Wren",
      "clip": "none"
    }
  ]
}
```

- `sightings` holds the last 24 hours, oldest first, at most 150. Each reply is a full replacement. A sighting missing from the new reply has expired or been deleted, and the screen must drop it and any clip it holds.
- `state` is `listening`, `paused`, `checking` (readings are late or the clock is not confirmed) or `offline`. Only the cloud reports `offline`.
- `clip` is `none`, `ready` or `removed`.
- Screens must measure age against `now`, not their own clock.
- Ask at most every 5 seconds at home and every 30 seconds from the cloud. Stop asking while the page is hidden.
- The feed must not contain coordinates, network details, "possible bird" hints, or dog, squirrel or bat events.

### Clip

One clip is the exact three-second window that matched, resampled to 32,000 Hz.

- WAV, 16-bit PCM, one channel, 96,000 samples, **exactly 192,044 bytes**.
- The first 44 bytes are always the same, so a clip carries no hidden metadata:

  `5249464624ee020057415645666d74201000000001000100007d000000fa0000020010006461746100ee0200`

- Content type `audio/wav`.

## Home

### Address

- Plain HTTP on TCP port 8780.
- The name is `yardchorus-XXXX.local`, where `XXXX` belongs to one station. The IPv4 address also works. A browser treats the name and the address as different sites, so a pass given to one does not work on the other.
- The station must refuse a request when:
  - the sender is not on a private, link-local or loopback IPv4 address. Loopback is a browser on the station itself.
  - the `Host` header is missing, repeated, or not one of the station's own names and addresses with the port
  - it is a `POST` or `DELETE` and `Origin` is not the same address
- The home door must not depend on `Sec-Fetch-Site`. Browsers leave it out on plain HTTP addresses.
- The home door sends no cross-origin headers. All page files come from the station.

**What plain HTTP means.** Home traffic is not encrypted beyond the Wi-Fi's own protection. Someone already on the network who can intercept traffic could read the feed, or copy a pass until it is removed. That is why a pass alone can only view and pause listening, and why every other change also needs the card code. Someone who copied a pass could keep pausing the station until that device is removed. They could never start its microphone.

### Card code

- 16 characters from `0123456789ABCDEFGHJKMNPQRSTVWXYZ`, printed in four groups. Generate it with a secure random source, one per station.
- To use a typed code, remove hyphens and spaces, change to upper case, then change `I` and `L` to `1` and `O` to `0`.
- The code must never be sent over the network. A QR code on the card may carry it after `#` in the address, because browsers do not send that part. The page must remove it from the address bar at once.
- A scanned address is the home door's address, `/`, `#` and the code: `http://yardchorus-XXXX.local:8780/#YC7K-3M9Q-T2RV-8XHD`. The code is either the 16-character card code, with or without hyphens, or the eight digits that add a viewer. The page ignores anything else.
- The page proves it knows the code:

  `proof = HMAC-SHA256(key = code, message)` in lowercase hexadecimal, where the message is four lines joined by single newlines with none at the end: `yc-home-1`, the action, the nonce, the argument.

Test values:

| | |
| --- | --- |
| Card code | `YC7K-3M9Q-T2RV-8XHD` |
| Action | `pair-owner` |
| Nonce | `00112233445566778899aabbccddeeff` |
| Argument | `Kitchen tablet` |
| Proof | `f248a70f55610fd64e1726dd08bffba23fb149815f65b5140428abea9fc157d2` |

**A new card.** `new-card` and `erase` replace the code without sending it. Both sides work out the next one: `HMAC-SHA256(key = old code, message = "yc-card-1", newline, the nonce of that request)`. The first 80 bits, five at a time from the top, are the 16 characters. For the card code and nonce above, the next code is `GJPJXNHRTASZE08Q`. Someone who knows the old code and recorded the request can work it out too, so a code that a stranger on the same Wi-Fi may know is not safe to replace this way, and `erase` does not help either. A fresh code must be made at the station itself.

Browsers do not offer their built-in crypto functions on plain HTTP pages, so the page needs its own SHA-256 and HMAC, tested against published values.

### Pairing

**The first device is the owner's.** Until an owner is paired, the home door offers only the setup page.

1. `POST /v1/challenge` returns a nonce. It works once and lasts 60 seconds.
2. `POST /v1/owner` with action `pair-owner` and the proof. The station replies with an owner pass.

**Every other device is a viewer.**

1. The owner uses `add-viewer`. The station returns an eight-digit code that works once and lasts 10 minutes.
2. The new device sends it to `POST /v1/pair`, by scanning a QR code or typing it, and receives a viewer pass.

**A pass** is 32 random bytes in a cookie named `yc_pass` with `HttpOnly`, `SameSite=Strict`, `Path=/` and a 90-day life. The station stores only its SHA-256 hash. It renews the 90 days when the pass is used. Passes survive a restart.

**The station's own screen** pairs with the card code. It opens the home door's loopback address with `#screen-` and the code, which the station gives it in a private file. It is paired only while [setup](#first-setup) lasts.

**Limits.**

- An eight-digit code ends after 5 wrong tries. After 20 wrong codes in an hour from any devices, `POST /v1/pair` closes for 10 minutes. Nothing else closes.
- After 20 wrong `pair-owner` proofs in an hour from one sender, `pair-owner` closes for that sender for 10 minutes.
- The station must accept a right proof that comes with an owner pass, whatever other devices have sent. A device with an owner pass keeps its nonces even when others ask for many.
- These limits do not protect the card code. It has 80 random bits, so guessing it over a network is not practical at any speed the station can answer. That holds only while the code is made with a secure random source and never chosen by a person.
- At most 20 devices can be paired.
- One address can hold at most 8 of the 24 connections. Three or more addresses can still fill them all, and one computer can take several addresses. New connections are then refused for as long as that goes on. A request that is slow ends after 10 seconds, and listening does not depend on this server. This draft accepts that.
- A request line and its headers may have 8 KB together.

### Requests

| Request | Needs | Result |
| --- | --- | --- |
| `GET /v1/status` | Nothing | `{"v":1,"pairing":"setup"}` or `"paired"`. Nothing else. |
| `POST /v1/challenge` | Nothing, and no body | `{"v":1,"nonce":"…","expires_s":60}` |
| `POST /v1/pair` | Eight-digit code | 204 and a viewer pass |
| `GET /v1/feed` | Any pass | The feed |
| `GET /v1/clips/{id}` | Any pass, and home clips on | One clip |
| `DELETE /v1/pass` | Any pass | Forgets this device |
| `GET /v1/listening` | Any pass | `{"v":1,"listening":false,"paused_by":"Kitchen tablet","unsaved":false}` |
| `POST /v1/pause` | Any pass, and no body | Pauses listening |
| `GET /v1/settings` | Owner pass | Current choices, paired devices and sharing state |
| `POST /v1/owner` | Proof, and an owner pass except for `pair-owner` | Result of the action |

| `GET /v1/setup` | Owner pass, during first setup | Which step comes next, and the answers so far |
| `GET /v1/places?q=…` | Owner pass, during first setup | Up to 8 towns from the station's own list |

<!-- example: pair -->
```json
{ "v": 1, "code": "40718236", "label": "Living room tablet" }
```

<!-- example: owner-action -->
```json
{
  "v": 1,
  "action": "pair-owner",
  "arg": "Kitchen tablet",
  "nonce": "00112233445566778899aabbccddeeff",
  "proof": "f248a70f55610fd64e1726dd08bffba23fb149815f65b5140428abea9fc157d2"
}
```

| Action | Argument | Effect |
| --- | --- | --- |
| `pair-owner` | Device label, 1 to 40 characters | Pairs this device as an owner |
| `add-viewer` | empty | Returns `{"v":1,"code":"…","expires_s":600}` |
| `remove-device` | Device number from the settings | Ends that pass |
| `remove-all` | empty | Ends every pass, including this one |
| `home-clips` | `on` or `off` | Lets paired devices play clips at home |
| `near-screen` | `on` or `off` | Pauses matching while a home clip plays. For a screen the microphone can hear. Clips pause matching for at most 24 seconds of any minute, and for at most 16 of them for one device. After that the station answers `slow_down` for clips. |
| `share` | `on` or `off` | Starts or stops cloud sharing. `on` returns the link code below. |
| `share-confirm` | The `station_id` | Accepts the account that linked the station |
| `share-clips` | The version of the consent text shown, or `off` | Lets the station upload clips |
| `share-erase` | empty | Stops sharing and asks the cloud to delete everything |
| `new-card` | empty | Replaces the card code. Paired devices stay. |
| `home-viewing` | `on` or `off` | Opens the home door to the network, or keeps it on the station itself |
| `listening` | `on` or `off` | Resumes or pauses listening. Only this action resumes it. |
| `setup-again` | empty | Goes back to first setup with the answers kept. Listening stops until it is finished. |
| `erase` | empty | Deletes the birds, the settings and every pass, and replaces the card code. Refused with `not_allowed` while sharing is on or the station still holds a key, because it could not ask the cloud for a deletion afterwards. |
| `setup-…` | See [first setup](#first-setup) | One answer. Refused with `not_allowed` when setup is over. |

`home-viewing`, `listening`, `setup-again`, `erase` and the two requests about listening work only on a station that runs as a service. Others answer `not_allowed`. Its settings then also have `box`: `listening`, `paused_by`, `problem` (`null`, `microphone` or `listening`), `screen`, `address`, `claimed` and `unsaved`.

- `paused_by` is the label of the device that paused listening, or `null`. The first pause keeps its label. Every paired device can read it.
- `claimed` is true once another device answered for the station's `.local` name with an address that the station never had, over IPv4 or IPv6. It ends one hour after the last such answer. The page must warn the owner.
- `unsaved` is true while listening is paused or home viewing is off, but the station could not save that yet. The station must stop first and save second, and must keep trying. A slow save must not delay the stop. The reply to `listening` and `home-viewing` is then `{"v":1,"unsaved":true}` instead of 204.
- `POST /v1/pause` is the only change that needs no proof, because it can only turn the microphone off. Owners and viewers may use it, also during first setup. It answers like `listening`, and the rules for `Host` and `Origin` hold. A pause has no end of its own. Pausing a paused station changes nothing, so a second pause can neither shorten nor replace the first.
- The cloud has no request that pauses or resumes a station, and a station must not take one from a cloud reply.
- `erase` first saves the wish together with the new card code. After a 503 or no reply to `erase` or `new-card`, the page must show the new code and say that either code may be the valid one.
- `home-viewing` is refused with `not_allowed` during first setup.

<!-- example: settings -->
```json
{
  "v": 1,
  "home_clips": false,
  "near_screen": false,
  "devices": [
    { "device": 1, "label": "Kitchen tablet", "role": "owner", "last_seen": 1782475200 },
    { "device": 2, "label": "Living room tablet", "role": "viewer", "last_seen": 1782471600 }
  ],
  "sharing": {
    "state": "on",
    "account_hint": "r…@example.com",
    "clips": "off",
    "clips_text": null,
    "waiting": 0,
    "last_sent": 1782475140,
    "problem": null,
    "erasing": false,
    "notice": null,
    "unsaved": false
  }
}
```

`sharing.state` is `off`, `linking`, `confirm`, `on`, `retrying` or `ended`. The page must tell the owner about these when they are present:

- `user_code`, `verify_url` and `expires_s` appear only while the state is `linking`, so that a reloaded page can still show the link code. `expires_s` is the time left.
- `station_id` appears only while the state is `confirm`. `share-confirm` needs it.
- `problem` says why sharing ended, why a link failed or why something was refused. It is a code from the [error table](#errors) or one of these: `denied` or `expired` for a link, `no_answer` after 14 days without a valid reply, `not_erased` when 14 days passed before the cloud confirmed an erase, and `not_saved` when the station could not read, trust or save its sharing settings at start, so sharing and clips started off, and `asked_again` when setup asked for the household's consent again and so turned them off. The station must not write over settings it cannot read. It keeps trying to read them, and refuses to turn sharing on until it can. Then sharing is still off, and the station keeps only its key and a wanted erase.
- `erasing` is true from `share-erase` until the cloud confirms it, also while the station cannot read its settings and so cannot ask yet. Sharing cannot be turned on in that time.
- `unsaved` is true while something that was turned off is off, but the station could not save that yet. The station must stop first and save second, and must keep trying to save.
- `notice` is the cloud's closing notice, up to 500 characters of plain text.
- While the state is `off` or `ended`, `account_hint` is present only if the station still holds a key for a later erase.

### First setup

Until setup is finished, a station that runs as a service answers the feed with `setting_up`, and its microphone is off.

- Setup uses the same pairing, passes and proofs as everything else. There is no second way in, no default password and no open network.
- `GET /v1/setup` is the only reply that contains the place, rounded to 0.1 degrees. It ends with setup. The feed and the settings never contain it.
- Its reply also has `claimed`, as above, and `agreed`, which is true if the household agreed before, to this text or an earlier one.
- An agreement counts only for the exact version it was given for. A station with a new text does not listen until the household was asked again. Setup then opens to the network as at first. Other answers are kept, but the microphone is tested and chosen again, and only `setup-finish` starts listening, also after a restart.
- Each answer is saved at once. Setup goes on at the same step after a closed page or a power cut.

| Action | Argument | Effect |
| --- | --- | --- |
| `setup-consent` | The version of the text shown | Turns off sharing, clips, sound on phones, weather and bats, then records that the household agrees, to which version, and when. An earlier agreement is removed first. If something cannot be turned off, nothing is recorded, the earlier agreement stays removed and the reply is 503. Must come first. Refused with `clock` while the station does not know the time. |
| `setup-place` | Latitude, comma, longitude | Saves both, rounded to 0.1 degrees, and asks for the time zone again |
| `setup-zone` | A time zone name | Confirms the time zone |
| `setup-model` | The version of the terms shown | Records agreement and downloads the bird model |
| `setup-test` | A listed microphone | Opens it for 12 seconds and reports only how loud it is |
| `setup-microphone` | A microphone that was tested | Chooses it |
| `setup-name` | 1 to 50 characters | The name on screens |
| `setup-finish` | `home` or `no-home` | Ends setup and starts listening. `home` lets paired devices watch. With `no-home` every pass ends, before the answer is saved. |
| `setup-phone` | empty | Only from the station's own screen: returns a code that one phone can use to go on with setup |

**The code from `setup-phone`** is made like a card code and is proved in the same way. It pairs one device, within 10 minutes. That device can then prove only `setup-…` actions with it. It ends when setup ends, when the screen asks for another, or when the station restarts. The reply that carries it goes only to a loopback address. The card code still works for everything.

## Cloud

All cloud requests use HTTPS with normal certificate checks. The station must not follow redirects. Paths are relative to one service address built into the release.

### Linking a station

Only an owner whom the operator has approved can link a station. An invited viewer cannot.

1. The owner uses `share` with `on`. The station calls `POST /v1/link/start` and passes `user_code`, `verify_url` and `expires_s` to the page.
2. The station's page shows `user_code` and a link to the sharing site. The owner signs in there and approves the code.
3. The station calls `POST /v1/link/poll` with `device_code` until it gets its station ID and key.
4. **The station shows part of the approving account's address and waits.** The owner checks it and uses `share-confirm`. Until then the station sends nothing. This stops someone else from claiming the station.
5. The station calls `POST /v1/box/confirm`. The cloud accepts sightings only after this.

<!-- example: link-start -->
```json
{ "v": 1 }
```

<!-- example: link-start-reply -->
```json
{
  "v": 1,
  "device_code": "Zk3v0m1Jt8xW5qYb7nRc2dLf9hGs4pKa6uEoTiVxQzM",
  "user_code": "BCDF-GHJK",
  "verify_url": "https://sharing.example.org/link",
  "expires_s": 600,
  "interval_s": 5
}
```

<!-- example: link-poll -->
```json
{ "v": 1, "device_code": "Zk3v0m1Jt8xW5qYb7nRc2dLf9hGs4pKa6uEoTiVxQzM" }
```

<!-- example: link-poll-reply -->
```json
{
  "v": 1,
  "status": "approved",
  "station_id": "0123456789abcdef0123456789abcdef",
  "station_key": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
  "account_hint": "r…@example.com"
}
```

`status` is `pending`, `approved`, `denied` or `expired`. The key is returned once. The cloud stores only its SHA-256 hash.

`POST /v1/box/confirm` carries the headers described under [Sending sightings](#sending-sightings):

<!-- example: box-confirm -->
```json
{ "v": 1 }
```

The cloud answers a successful `confirm`, `consent`, clip upload or `DELETE /v1/box` with 204 and no content.

**Turning sharing off** stops sending at once. The station keeps its key only so that the owner can still use `share-erase` later. It must not use the key for anything else. No update or restart may turn sharing on again. If the cloud answers `update_needed` to an erase, the station keeps asking at the usual pace and continues after an update. Turning sharing on again needs a new link.

**Limits on codes.** Anyone can ask the cloud for a link code or a sign-in code, so the cloud should limit each sender: 10 link codes and 20 sign-in codes an hour, unless its operator sets others. It answers `slow_down` beyond that.

- It may use a sender's network address only if the hosting service itself writes it on every request. It must not trust an address the sender could have written. It keeps only a keyed hash, for one hour. All IPv6 addresses of one /48 network are one sender. If the expected address is missing or is not a single address, all such requests together are one sender.
- One email address gets one sign-in code at a time. While a code still works and is unused, asking again sends nothing and leaves that code valid.
- Every answer to a request for a sign-in code must be the same for known and unknown addresses.

### Checking the cloud before sending

At each start and every 24 hours, before it sends its key, the station must check that the service knows it. This protects a station whose service address has passed to a stranger.

1. The station sends `POST /v1/box/hello` with its `station_id` and a new random nonce, and no key.
2. The cloud replies with `proof = HMAC-SHA256(key = SHA-256 of the station key, message)`. The message is four lines joined by single newlines with none at the end: `yc-cloud-1`, the service host, the station ID, the nonce.
3. If the proof is wrong, the station must not send its key or any data.
4. For a station it does not know, the cloud answers `bad_key` or `sharing_ended`. The station accepts either one and stops sharing.

The service host is the host name in lowercase. A colon and the port follow only if the address names a port other than 443. The station takes it from the service address built into its release. The cloud must take it only from its own configuration, never from a request. A stranger who holds an old address can pass the question on to the real service, but the answer then names another host and does not fit. For the same reason a cloud must stop answering for an old host before it gives that address up.

<!-- example: hello -->
```json
{
  "v": 1,
  "station_id": "0123456789abcdef0123456789abcdef",
  "nonce": "ffeeddccbbaa99887766554433221100"
}
```

<!-- example: hello-reply -->
```json
{ "v": 1, "proof": "9a1156b7b90550389424e99962490cd4439f7f4780ca0bd59d22a75cbf68721d" }
```

Test values: with the host `sharing.example.org`, the station ID and key above and the nonce `ffeeddccbbaa99887766554433221100`, the proof is `9a1156b7b90550389424e99962490cd4439f7f4780ca0bd59d22a75cbf68721d`. The key for this HMAC is the 32 raw bytes of the hash, `ea866a757e4c38babfa8127cbe9a409d3e1f93a00ff1488ff735fcf917afffd0`.

### Sending sightings

`POST /v1/box/events` with `Authorization: Bearer` and the station key, and an `X-Station` header with the station ID. Every request after `hello` carries both.

<!-- example: events -->
```json
{
  "v": 1,
  "sent_at": 1782475260,
  "station": {
    "name": "Garden",
    "state": "listening",
    "last_heard": 1782475258,
    "app": "0.3.0",
    "model": "birdnet-plus-3.0.1"
  },
  "sightings": [
    {
      "id": "778f369fe3f5858820b87eecc0edb92e",
      "at": 1782475200,
      "species": "Cardinalis cardinalis",
      "name": "Northern Cardinal"
    }
  ]
}
```

<!-- example: events-reply -->
```json
{
  "v": 1,
  "accepted": ["778f369fe3f5858820b87eecc0edb92e"],
  "rejected": [],
  "next_after_s": 120,
  "clips": "accepting"
}
```

- **This is the complete list of what is sent.** The cloud must reject an unknown field with `unknown_field`, so a mistake cannot quietly store more.
- `rejected` lists the `id` of each refused sighting, as `accepted` does. The station does not send those again.
- `clips` is `accepting` or `paused`. The station uploads clips only while it is `accepting`.
- Only birds heard after the owner confirmed the account are sent.
- `station.name` is the station's own name, 1 to 80 characters, set on the station. The page must suggest avoiding an address or surname. A separate nickname for sharing is later work.
- Send at most every 120 seconds when there is something new, and otherwise every 600 seconds to show the station is online. The cloud reports `offline` after 1,500 seconds.
- At most 200 sightings and 64 KB in one request.
- The cloud rejects a sighting more than 120 seconds in the future or more than 48 hours old. The station sends nothing until its clock is confirmed.
- Without a connection the station keeps up to 24 hours of sightings, 1,000 at most, and drops the oldest first.
- The station leaves out species on its sensitive-species list. The cloud applies the same list again. This list is provisional and needs a review by someone who knows which birds are at risk in each region:

<!-- example: sensitive-species -->
```json
[
  "Centrocercus minimus",
  "Dryobates borealis",
  "Falco rusticolus",
  "Grus americana",
  "Gymnogyps californianus",
  "Leuconotopicus borealis",
  "Setophaga chrysoparia",
  "Strix nebulosa",
  "Strix occidentalis",
  "Vireo atricapilla"
]
```

### Sending clips

Clips need their own choice. On `share-clips`, the station first calls `POST /v1/box/consent`. The cloud must refuse clips without a current consent.

<!-- example: consent -->
```json
{ "v": 1, "clips": true, "text_version": "2026-12-draft-1", "at": 1782475000 }
```

`text_version` names the consent text the owner saw. It is required when `clips` is true and optional when it is false.

The station may upload a clip only when **all** of these hold:

1. The clip choice was on when the sound was heard, and still is.
2. The sound is the repeated, full-window match of a bird. Dog clips and other sounds never qualify.
3. The clip and each half of it scored below the speech limit for clips. That limit is stricter than the one for listening.
4. The window before it and the window after it also passed the speech check. If either is missing, the clip does not qualify.
5. Ten minutes have passed, so the owner can turn sharing off first.
6. The station has not been paused since.

Then it sends `PUT /v1/box/clips/{id}` with the clip as the body and its SHA-256 in `X-Content-SHA256`, in lowercase hexadecimal. The sighting must already be accepted. The cloud checks the exact length, the fixed header and the hash.

- The cloud answers `consent_needed` only when there is no current consent. The station then turns the clip choice off.
- For one clip that the current choice does not cover, such as a sound heard before the choice was made, the cloud answers `not_found`. The station drops that clip only. It must not turn the choice off.
- At most 60 clips a day from one station.
- Clips wait in memory only. A restart, a pause, or turning the choice off discards them. The station must not write them to its card.
- **The speech check lowers the chance of a voice in a clip. It cannot rule one out.** The consent text must say so.

### Watching from the cloud

- Every request needs a signed-in person who is the owner or an invited viewer of that station.
- The feed has the shape above. History beyond 24 hours uses the same sighting objects.
- A clip must be fetched with the person's own sign-in, checked at each request, and served with `Cache-Control: private, no-store`. Do not use links that work without a sign-in.
- An invitation is for one email address, works once and ends after 7 days.
- A viewer can look and listen. Only the owner can invite, remove or delete.

### Keeping and deleting

| What | Kept in the cloud |
| --- | --- |
| Clips | 7 days from the time heard |
| Sightings | 30 days |
| Station and account | Until deleted |
| Who asked for a sign-in or link code: a keyed hash of the network address, never the address itself | 1 hour |
| That a sign-in code was sent, for people who may sign in | 10 minutes, or until the next cleanup |

- The owner can delete one clip, all clips, one sighting, or the whole station.
- Deleting all clips covers every sound heard up to that moment, also those still waiting on the station or being uploaded. The cloud answers `not_found` for them.
- A deleted item must disappear from every reply at once. The stored file must be gone within one hour.
- Turning clips off stops uploads at once. The page then says how to delete clips already shared: on the sharing site, or with `share-erase`. A home action that deletes only the shared clips is later work.
- `share-erase` calls `DELETE /v1/box`, which deletes sightings, clips, viewers, invitations and the key.
- A deleted `id` stays refused for 48 hours, so a delayed upload cannot bring it back.
- Restoring a backup must not bring back deleted items.
- The service must publish how long its backups keep deleted sightings.

## Errors

<!-- example: error -->
```json
{ "v": 1, "error": { "code": "slow_down", "retry_after_s": 300 } }
```

| Status | Code | What the caller does |
| ---: | --- | --- |
| 400 | `bad_request`, `unknown_field` | Do not repeat. Drop the message and record the code. |
| 401 | `not_paired`, `bad_proof`, `bad_key` | Home: offer pairing. Station: stop sending and show the owner. |
| 403 | `not_allowed`, `consent_needed`, `unconfirmed` | Do not repeat until the owner acts. |
| 404 | `not_found` | Treat as deleted. |
| 409 | `sighting_first` | Send the sighting, then the clip once more. |
| 410 | `sharing_ended` | Stop, forget the key and tell the owner. |
| 413 | `too_large` | Drop the message. |
| 426 | `update_needed` | Stop sending and tell the owner an update is needed. |
| 429 | `slow_down`, `daily_limit` | Wait `retry_after_s`, between 1 second and 1 day. |
| 503 | `unavailable`, `clips_paused` | Wait, then try again. |

The home door also answers 409 `setting_up` for the feed during first setup, and 503 `clock` when an answer needs the right time. The cloud never sends these.

- For a network failure or 5xx, wait 1 minute, then double up to 30 minutes, with some randomness.
- **Sharing problems must never stop listening or home viewing.** They run apart from the listener.
- Replies and logs must not contain keys, passes, codes, addresses or sound.
- The station must ignore anything in a reply that this page does not describe.

## Versions

- The version is in the path and in `v`.
- Within version 1, replies may gain optional fields, and readers must ignore fields they do not know. Requests to the cloud may gain a field only after this page lists it.
- A change that sends anything new from a home is a new choice for the owner. An update must not turn it on.
- The cloud keeps accepting a version for at least 180 days after its replacement is released. After that it answers `update_needed`.
- A station that stopped for `update_needed` starts sending names again once it is updated, unless the owner turned sharing off or asked for an erase in the meantime. Clips stay off until the owner chooses them again.

## Ending the service

1. The operator gives at least 60 days' notice by email and in `notice`, an optional short text in the events reply. The station shows it as plain text.
2. Owners can download their sightings as CSV and their remaining clips.
3. The cloud then answers `sharing_ended`, and stations return to home use.
4. A station that has had no valid cloud reply for 14 days stops trying, clears its queue and tells the owner. It starts again only when the owner turns sharing on.
5. The operator deletes the stored data and keeps the address registered for at least two years.

Home viewing does not depend on any of this.
