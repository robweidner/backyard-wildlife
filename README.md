# Backyard Wildlife

Turn a Raspberry Pi and a USB microphone into a local field guide. Watch recent species rotate across the screen, tap a bird for a listening tip, or play **Name that bird** with clips from your own yard.

**[v0.1.1 source preview](https://github.com/robweidner/backyard-wildlife/releases/tag/v0.1.1)** The display and listener run on the same computer. That release has no cloud account, household-specific artwork, remote TV pairing or phone access. The code on `main` also contains [unreleased phone and tablet viewing](#watch-on-a-phone-or-tablet-unreleased), which is off by default. A self-contained demo runs without a microphone, model downloads or third-party Python packages.

## Try the demo

On Linux or macOS with Python 3.11 or newer, extract the [source ZIP](https://github.com/robweidner/backyard-wildlife/releases/download/v0.1.1/backyard-wildlife-v0.1.1-source.zip). Open a terminal in the extracted folder. Run the two Python commands below. To use Git instead, run all four commands.

```sh
git clone --branch v0.1.1 https://github.com/robweidner/backyard-wildlife.git
cd backyard-wildlife
python3 -m backyard --check
python3 -m backyard --demo
```

Open the private URL printed in the terminal in a recent Chromium browser on that computer. Keep the full URL private. The page removes its session key from the address bar. To reconnect, use the original URL from the terminal. Press Ctrl+C to stop.

The demo simulates birds and weather and uses example coordinates. It contains no recordings. Tap the species count to see the last five minutes. Tap a bird to hold its card, then **Resume** to rotate every 12 seconds. **Show yard** hides the controls.

## Read the listening indicator

On a live station, **Listening** pulses when a new three-second microphone reading arrives. **Possible bird** appears in amber for up to ten seconds. The listener saw evidence of a call but has no firm identification. These hints never add a species, a log entry or a recording. **Bird matched** highlights the species in green. The five-minute count includes only matched species. **No IDs** means no species met the match rule in that period. **Ignoring playback** means the listener is briefly skipping its own sound. **Checking mic** means the readings have stopped arriving on time.

## Hear the touchscreen

On Raspberry Pi OS with ALSA, run `python3 tools/display.py` in a second terminal. Paste the private station URL into that Chromium window. The launcher selects HDMI when one Pi output reports audio support. Otherwise it keeps the browser default. Other apps keep their own output settings.

Open **Sound** and tap **Test speaker**. Listen for two short notes. The test uses no recordings. If you hear nothing, check the display's speakers and volume.

To play new recordings, start the listener with `--clips`. Open **Sound** and turn on **New calls**. Playback permission lasts for one visit by default. Possible calls, matches without recordings and earlier clips stay quiet. Recordings can include nearby voices.

On a dedicated display, turn on **Remember on this Pi** to keep the piano, new calls and chime switches through restarts and software updates. If you select this first, choose **Allow and remember** when enabling **New calls**. **Mute all** saves silence when remembering is on. Turning off **Remember on this Pi** removes the saved choices and leaves this visit unchanged. The station stores only three switches in `~/.local/state/backyard-wildlife/sound.json`. Demo sessions and sessions without `--clips` leave that file alone.

If the browser needs a gesture, tap **Tap for sound**. For hands-free playback, close the station browser and start it from the source checkout with `python3 tools/display.py --autoplay`. This lets any page in that dedicated Chromium session start audio without a tap. Use it only for the station. The listener still needs `--clips` and your playback permission.

## Listen on a Pi

Use 64-bit Linux, Python 3.11 or 3.13, a working desktop browser and an ALSA USB microphone. The listening model uses about 0.9 GB of memory on a desktop processor. It has not yet been measured on a Raspberry Pi. Plan for a Pi 4 or Pi 5 with 4 GB or more, and [time it on your board](docs/birdnet3.md) before relying on it. Check local time and time zone first. Obtain household consent before listening. Place the microphone away from private conversations.

On Raspberry Pi OS with Python 3.11 or 3.13, install the tools and keep the virtual environment outside the checkout.

```sh
sudo apt install python3-venv alsa-utils
python3 -m venv "$HOME/.local/share/backyard-wildlife/venv"
. "$HOME/.local/share/backyard-wildlife/venv/bin/activate"
python -m pip install -r requirements.txt
arecord -L
```

Listening uses the BirdNET+ V3.0 audio model and the BirdNET+ Geomodel V4.0 by the BirdNET team. Read their [model license](https://github.com/birdnet-team/model-converter/blob/main/MODEL_LICENSE.md) and [acceptable use policy](https://github.com/birdnet-team/model-converter/blob/main/ACCEPTABLE_USE.md) first. The following command downloads four files, about 390 MB, to your user account and verifies their pinned sizes and SHA-256 digests. These files are separate from the code and required only for listening.

```sh
python -m backyard --fetch-models
```

Replace the device and example coordinates below. Choose a named device from `arecord -L` and use approximate latitude and longitude for regional and seasonal filtering and sunlight. West and south are negative. The station uses the system time zone for the model calendar and display.

```sh
python -m backyard --listen --device plughw:CARD=Device,DEV=0 \
  --latitude 40 --longitude -75 --name "Garden" --overlap
```

Wait a few seconds for the first fresh microphone reading. Closing the browser leaves the listener running. **Press Ctrl+C in the terminal to stop listening.** Creating the empty file `~/.local/state/backyard-wildlife/PAUSE` also stops live capture and blocks the next start. Move it aside and start a new session to resume.

| Option | What changes |
| --- | --- |
| `--overlap` | Analyze the whole three seconds and each half. Each species gets at most one vote per window. This triples the processing. Extra checks pause at 78 °C and resume after cooling to 74 °C if a temperature sensor is available. They are also skipped whenever they would not finish before the next window is ready, and they pause for a minute after a window takes more than two seconds. |
| `--threads N` | Use one to four processor threads for the audio model. The default is two. |
| `--timing` | Print the analysis time for every 100 windows in the terminal. |
| `--clips` | Keep up to 48 repeated bird matches and 12 dog samples in memory. Allow playback in the browser. A quiz appears when there are three illustrated species and at least one playable bird. |
| `--bats` | Try a native 96 kHz mono S16_LE input for possible ultrasonic sweeps. If unavailable, the station tries normal 48 kHz listening. A high sample rate alone cannot establish microphone sensitivity. |
| `--weather` | Show the temperature and sky conditions. Tap the temperature for wind, humidity and the time of the reading. |
| `--photos DIR` | Use your own local `sunset.jpg`. Optional matching `dawn.png`, `noon.png`, `dusk.png` and `night.png` blend as the sun moves. Keep each image under 20 MB outside the repo. Without images a landscape follows the sun. |

Add `--no-` in front of a choice, for example `--no-clips`, to turn off one that is saved.

### Keep your settings

The station can read its settings from `~/.local/state/backyard-wildlife/settings.json`, so `python -m backyard --listen` is enough. Anything you type still wins for that run.

```json
{
  "v": 1,
  "name": "Garden",
  "latitude": 40.0,
  "longitude": -75.0,
  "zone": "America/New_York",
  "device": "plughw:CARD=Device,DEV=0",
  "consent": { "at": 1782475200, "text": "2026-12-draft-4" },
  "overlap": true
}
```

- **`consent` is needed whenever this file exists.** `at` is when the household agreed, in seconds since 1970 (`date +%s` prints the time now). `text` is the version of the text they agreed to. The text is in `web/view/setup.js`, and its version is `CONSENT` in `backyard/settings.py`. Read the text with everyone at home first. After an update with a new text, ask again and change this entry. Without it the microphone stays off, even if everything else is there or typed.
- `overlap`, `clips`, `bats`, `weather` and `home` are off unless they are `true`. `home` lets [paired phones and tablets](#watch-on-a-phone-or-tablet-unreleased) on your network watch. Agreeing to listening does not turn it on. `photos` is the full path of a folder.
- The location is rounded to 0.1 degrees.
- Make the file private with `chmod 600`. The station refuses a file that others can read, a link, or a damaged file. It then says what is wrong and leaves the microphone off.

### Local weather

Add `--weather` to the `--listen` command to enable estimates from [Open-Meteo](https://open-meteo.com/). The free service is for [non-commercial use](https://open-meteo.com/en/terms). Data are available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The display rounds values and converts units. Tap the temperature to switch between °F and °C.

With weather on, the station sends coordinates rounded to one decimal place. The provider also sees the station’s public IP address. No audio, station names or bird data go to the weather service. The demo makes no weather requests.

The station checks for new conditions about every 15 minutes. It shows the reading time after 30 minutes and hides readings after two hours. Listening works without a weather connection.

## Watch on a phone or tablet (unreleased)

**This part is not in any release. It is off by default and has not been tested on a Raspberry Pi, a phone or a tablet.** So far it has only run with a simulated station and desktop Chromium. There is no sharing service to connect to yet.

It has two separate parts:

- **Home viewing.** `--home` serves a second page on port 8780 for devices on your own network. The first device pairs with a card code that the station creates. Others join with an eight-digit code. Bird sounds on these screens are a separate choice, off at first. Home traffic is plain HTTP. Someone already on your Wi-Fi who can intercept it could read the page or copy a device's access. A connected device can also pause a station that runs as a service. Starting it again and every other change also need the card code.
- **Sharing.** `--home --share-url ADDRESS` lets the owner link the station to a sharing service from the settings page. Nothing is sent until the owner turns sharing on and confirms the account. It then sends bird names, the times they were heard, and the station's name, state, last reading and software versions. Sound clips are a second choice, also off. The [station protocol](docs/protocol.md) lists everything that is sent.

**Shared clips can contain voices.** The station looks for speech before it sends a clip, but this has not been tested on real voices. Do not rely on it. Share clips only if everyone who may be heard agrees.

### Set up a box from a phone

`python -m backyard --station` runs the station as a household box. It asks for its settings on a page that a phone opens by scanning a card, or on the box's own screen. It then listens, and starts again after a power cut without anyone's help. [Setting up a box](docs/setup.md) describes the steps, the card and what a neighbor could do.

To start it at power-on, with or without a screen, see [Start at power-on](docs/services.md). That page also says how to pause, stop and remove it.

Try it on this computer with a pretend microphone, download and birds:

```sh
python3 -m tools.setup          # add --lan to use your own phone
```

### Try it with a simulated station

This needs Python 3.11 or newer and nothing else. It opens no microphone, uses made-up birds and a pretend sharing service, and stays on this computer.

```sh
python3 -m tools.slice
```

It prints the address of the home page with a card code, the address of the sharing site, and the pretend email codes. Type `stop` or `start` to switch the pretend service off or on, and `end` to finish.

To try only the home page from other devices on your network, run `python3 -m backyard --simulate --home`. It shows made-up birds and prints where to find the card code.

### What counts

The station captures 48 kHz audio and converts each three-second window to the 32 kHz the model expects. A bird counts only if the geo model gives it a seasonal score of at least 0.1 at your coordinates. A single audio score of at least 90% can appear on the display. Otherwise the same species needs two scores of at least 70% in separate windows 3 to 30 seconds apart. A human score above 20% discards the window. A bird recording or quiz clip also needs the bird to be the highest-scoring sound of the whole window, both times. A cardinal under a louder dog can appear on the display, but its clip is not saved as a cardinal.

These numbers are provisional. They were set for BirdNET+ V3.0 from one clean example recording and generated noise, without labeled yard recordings. Scores are model output, not the probability that a match is correct. We make no accuracy claim for this model in a yard until [a labeled comparison](docs/birdnet3.md) supports one. Additional detections stay in the log as metadata. The guide includes 22 illustrated species and falls back to the scientific name for others.

A loud bird can still mask a quiet one. [Our small controlled comparison](docs/overlap.md) shows when the extra passes helped. Counts describe recently detected species. The system cannot tell how many individual birds are present.

**Activity** groups likely dog sounds and possible squirrel sounds no more than 15 seconds apart into one event per kind. These are experimental sound matches. Bat passes require several descending ultrasonic sweeps. They are unconfirmed and have no saved audio.

### Privacy and storage

The station display's web server binds only to loopback. Access to matches, images you supply and replay requires the per-session key. The app does not upload audio unless you turn on the unreleased [sharing](#watch-on-a-phone-or-tablet-unreleased) and then its separate choice for clips. `--home` opens a second server to your local network. Live clips are optional and last only for the session, up to 24 hours. Speech screening and a replay cooldown reduce accidental recording and feedback. Clips can still contain voices. Never expose either server to the internet or paste a private URL or card code into an issue.

A local JSON log in `~/.local/state/backyard-wildlife/history.json` retains up to 150 bird matches and 512 events per wildlife log. The viewer hides entries older than 24 hours. Expired rows can remain on disk until another event rewrites the log. The log has no audio. To clear it, stop the listener and move the file aside. Models live in `~/.local/share/backyard-wildlife/models`.

## Updates and removal

For this preview, stop the listener before you switch releases. Extract the next release into a new folder. Check the new copy with `python3 -m backyard --check`. Reinstall dependencies if they changed. A station that listened with v0.1.1 or earlier must run `--fetch-models` again, because this version uses different model files. The earlier files in the models folder are no longer read. Keep them if you may go back to v0.1.1, which cannot listen without them. The optional [signed update installer](docs/updates.md) supports available-version notices, automatic installation while idle and rollback. A production release key and stable release are still pending. No automatic updates are enabled by cloning the project.

To uninstall, [remove the services](docs/services.md#pause-stop-and-remove) if you installed them, and stop the process. If you opted into the timer, [disable it](docs/updates.md) first. Move the checkout, virtual environment and the two user folders described above to a backup location. For the optional updater, also move its launcher in `~/.local/bin` and its two `backyard-wildlife-update` units in `~/.config/systemd/user`, then run `systemctl --user daemon-reload`. Keep your original photos.

## Development

Use the listening dependencies for the Python tests. They use fixtures and disposable signing keys. They do not open a microphone or download models. One test scores generated wind, water and television-like sound with the real model. It runs only where the model files were fetched. `python -m tools.bench` times the models on the same generated sound. The update tests require OpenSSH. WAV replay works without any external encoder. FFmpeg is only needed for the optional mixed-call comparison.

```sh
python -m unittest discover -s tests
```

For optional browser checks use Node 22.18 or newer.

```sh
npm install --no-save --package-lock=false @playwright/test@1.66.1
npx playwright install chromium
node tests/browser.mjs                      # the station display
node tests/view.mjs                         # the home page and the sharing site
node tests/setup.mjs                        # first setup, with a pretend box
python3 -m tools.slice --check              # a simulated station, both pages and a pretend service
node --test cloud/tests/protocol.test.mjs cloud/tests/functions.test.mjs   # what the sharing service accepts
```

All of them use simulated data and stay on this computer. The [sharing service](cloud/supabase/README.md) has more checks that need Docker. See [Contributing](CONTRIBUTING.md).

## Credits and terms

- Original code is [Apache 2.0](LICENSE). See [NOTICE](NOTICE).
- Each guide photo keeps its own attribution and license in [Credits](web/guide/Credits.txt). Guide entries link to source photographs and Cornell Lab of Ornithology species accounts.
- Listening uses the BirdNET+ V3.0 audio model (FP32 LiteRT file, release 3.0.1, [DOI 10.5281/zenodo.24362980](https://doi.org/10.5281/zenodo.24362980)) and the [BirdNET+ Geomodel V4.0](https://github.com/birdnet-team/geomodel/releases/tag/v4.0), copyright 2026 the BirdNET team. Both are under the Apache License 2.0, each with an acceptable use policy: [audio model license](https://github.com/birdnet-team/model-converter/blob/main/MODEL_LICENSE.md) and [policy](https://github.com/birdnet-team/model-converter/blob/main/ACCEPTABLE_USE.md), and the license and policy files in the geomodel release. The files are retrieved separately and are not part of this repository.
- Backyard Wildlife is an independent project. The BirdNET team does not endorse or maintain it. The policies ask that the models not be used for covert surveillance of people or to harm wildlife. Listen only with the consent of the people nearby.
- Towns and US ZIP codes in `web/places.txt` come from [GeoNames](https://www.geonames.org/), shortened and rounded, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Local weather is optional and comes from Open-Meteo, whose free service is for non-commercial use.
